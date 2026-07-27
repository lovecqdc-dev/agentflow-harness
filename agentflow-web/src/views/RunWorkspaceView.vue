<script setup lang="ts">
import { computed, onBeforeUnmount, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ApiError } from '../api/client'
import {
  getRun,
  getRunStateSnapshots,
  getRunSteps,
  getRunToolCalls,
  getRunTraces,
  streamRunEvents,
  type AgentRun,
  type AgentStateSnapshot,
  type AgentStep,
  type DetailPage,
  type ToolCall,
  type TraceSpan,
} from '../api/runs'
import { useAuthSession } from '../auth/session'

type DetailTab = 'steps' | 'toolCalls' | 'states' | 'traces'

interface PageState<T> {
  items: T[]
  page: number
  size: number
  total: number
  loading: boolean
  loaded: boolean
}

const terminalStatuses = new Set(['SUCCEEDED', 'FAILED', 'CANCELED', 'TIMEOUT'])
const route = useRoute()
const router = useRouter()
const auth = useAuthSession()
const runIdInput = ref('')
const run = ref<AgentRun | null>(null)
const activeTab = ref<DetailTab>('steps')
const runLoading = ref(false)
const refreshing = ref(false)
const pageError = ref('')
const autoRefresh = ref(true)
const currentStepNo = ref<number | null>(null)
const steps = reactive(createPageState<AgentStep>())
const toolCalls = reactive(createPageState<ToolCall>())
const states = reactive(createPageState<AgentStateSnapshot>())
const traces = reactive(createPageState<TraceSpan>())
let pollingTimer: number | null = null
let streamController: AbortController | null = null
let streamReconnectTimer: number | null = null
let streamConnected = false
let streamFailureCount = 0
let lastStreamEventId: string | null = null

const selectedRunId = computed(() => {
  const value = route.params.runId
  return typeof value === 'string' ? value : ''
})
const isTerminal = computed(() => run.value ? terminalStatuses.has(run.value.status) : false)

/**
 * 路由中的 Run ID 是页面唯一数据源。切换 Run 时清空旧租户数据，再加载状态和当前标签页。
 */
watch(
  selectedRunId,
  async (runId) => {
    stopLiveUpdates()
    lastStreamEventId = null
    streamFailureCount = 0
    resetWorkspace()
    runIdInput.value = runId
    if (!runId) {
      return
    }
    await loadRun(true)
    await loadActiveDetail()
    startLiveUpdates()
  },
  { immediate: true },
)

/** 第一次打开标签页时加载数据，已加载页仅在主动刷新或轮询时重新查询。 */
watch(activeTab, async () => {
  if (selectedRunId.value) {
    await loadActiveDetail()
  }
})

/** 自动刷新开启时优先建立 SSE，关闭或进入终态时立即释放长连接和轮询定时器。 */
watch([autoRefresh, isTerminal], () => {
  if (!autoRefresh.value || isTerminal.value) {
    stopLiveUpdates()
  } else {
    startLiveUpdates()
  }
})

onBeforeUnmount(stopLiveUpdates)

/** 将输入的 Run ID 写入路由，浏览器前进后退可恢复选择。 */
async function openRun(): Promise<void> {
  const runId = runIdInput.value.trim()
  if (!runId) {
    pageError.value = '请输入 Run ID'
    return
  }
  if (runId.length > 128) {
    pageError.value = 'Run ID 长度不能超过 128 个字符'
    return
  }
  pageError.value = ''
  await router.push({ name: 'run-detail', params: { runId } })
}

/** 查询 Run 安全元数据；404 和网络错误使用固定前端文案，不显示服务内部消息。 */
async function loadRun(initial: boolean): Promise<void> {
  if (!selectedRunId.value) {
    return
  }
  if (initial) {
    runLoading.value = true
  } else {
    refreshing.value = true
  }
  try {
    const latestRun = await getRun(selectedRunId.value)
    run.value = latestRun
    currentStepNo.value = latestRun.currentStepNo
    pageError.value = ''
  } catch (error) {
    run.value = null
    await handleApiError(error)
  } finally {
    runLoading.value = false
    refreshing.value = false
  }
}

/** 刷新 Run 状态及当前可见明细，避免后台运行期间展示相互矛盾的数据。 */
async function refreshWorkspace(): Promise<void> {
  await Promise.all([
    loadRun(false),
    loadActiveDetail(true),
  ])
  schedulePolling()
}

/**
 * 优先启动受认证 SSE。连接建立后停止轮询；连接失败期间保留五秒轮询，
 * 并在后台按有上限的退避时间重连，避免代理短暂抖动导致页面失去实时更新。
 */
function startLiveUpdates(): void {
  if (!autoRefresh.value || !run.value || isTerminal.value) {
    return
  }
  if (streamController !== null || streamReconnectTimer !== null) {
    return
  }
  connectRunStream()
}

/** 为当前路由 Run 建立一次流连接，回调始终校验路由，防止旧连接更新新 Run 页面。 */
function connectRunStream(): void {
  const runId = selectedRunId.value
  if (!runId || !autoRefresh.value || isTerminal.value) {
    return
  }

  const controller = new AbortController()
  streamController = controller
  void streamRunEvents(runId, {
    signal: controller.signal,
    lastEventId: lastStreamEventId,
    onOpen: () => {
      if (selectedRunId.value !== runId || controller.signal.aborted) {
        return
      }
      streamConnected = true
      streamFailureCount = 0
      stopPolling()
    },
    onEvent: (message) => {
      if (selectedRunId.value !== runId || !run.value) {
        return
      }
      lastStreamEventId = message.id || lastStreamEventId
      const event = message.data
      if (event.runId !== runId) {
        return
      }

      const stateChanged = run.value.status !== event.status
        || run.value.updatedAt !== event.updatedAt
        || currentStepNo.value !== event.currentStepNo
      run.value = {
        ...run.value,
        status: event.status,
        updatedAt: event.updatedAt,
      }
      currentStepNo.value = event.currentStepNo
      pageError.value = ''
      if (stateChanged) {
        void loadActiveDetail(true)
      }
      if (event.terminal) {
        stopLiveUpdates()
      }
    },
  })
    .then(() => {
      if (!controller.signal.aborted && !isTerminal.value) {
        handleStreamFailure()
      }
    })
    .catch(async (error: unknown) => {
      if (controller.signal.aborted) {
        return
      }
      if (error instanceof ApiError
        && (error.code === 'UNAUTHORIZED' || error.code === 'NOT_FOUND')) {
        await handleApiError(error)
        return
      }
      handleStreamFailure(error)
    })
    .finally(() => {
      if (streamController === controller) {
        streamController = null
      }
    })
}

/**
 * SSE 失败不覆盖已有 Run 数据，也不直接显示错误告警；普通状态轮询会继续验证服务可用性。
 * 429 容量限制使用更长的首次退避，其他网络故障从三秒开始逐步增加到三十秒。
 */
function handleStreamFailure(error?: unknown): void {
  streamConnected = false
  streamFailureCount = error instanceof ApiError && error.code === 'SSE_CAPACITY_EXCEEDED'
    ? Math.max(streamFailureCount + 1, 4)
    : streamFailureCount + 1
  schedulePolling()
  scheduleStreamReconnect()
}

/** 安排单个重连定时器，防止轮询完成、网络错误和组件 watch 同时创建重复连接。 */
function scheduleStreamReconnect(): void {
  if (!autoRefresh.value || !run.value || isTerminal.value || streamReconnectTimer !== null) {
    return
  }
  const delay = Math.min(30_000, 3_000 * (2 ** Math.min(streamFailureCount - 1, 4)))
  streamReconnectTimer = window.setTimeout(() => {
    streamReconnectTimer = null
    connectRunStream()
  }, delay)
}

/** 根据当前标签加载相应的租户范围分页接口。 */
async function loadActiveDetail(force = false): Promise<void> {
  if (!run.value) {
    return
  }
  if (activeTab.value === 'steps') {
    await loadPage(steps, getRunSteps, force)
  } else if (activeTab.value === 'toolCalls') {
    await loadPage(toolCalls, getRunToolCalls, force)
  } else if (activeTab.value === 'states') {
    await loadPage(states, getRunStateSnapshots, force)
  } else {
    await loadPage(traces, getRunTraces, force)
  }
}

/**
 * 加载分页数据时保留旧页，避免轮询导致表格闪烁；首次加载和切页仍显示明确加载态。
 */
async function loadPage<T>(
  state: PageState<T>,
  loader: (runId: string, page: number, size: number) => Promise<DetailPage<T>>,
  force = false,
): Promise<void> {
  if (!selectedRunId.value || (state.loaded && !force)) {
    return
  }
  state.loading = true
  try {
    const result = await loader(selectedRunId.value, state.page, state.size)
    state.items = result.items
    state.total = result.total
    state.loaded = true
  } catch (error) {
    await handleApiError(error)
  } finally {
    state.loading = false
  }
}

/** 页号变化后强制读取新页，后端 page 参数从 0 开始，因此 Element Plus 页号需要减一。 */
async function changePage<T>(state: PageState<T>, page: number): Promise<void> {
  state.page = page - 1
  state.loaded = false
  await loadActiveDetail(true)
}

/** 页大小变化时回到第一页，避免原页号超出新的总页数。 */
async function changePageSize<T>(state: PageState<T>, size: number): Promise<void> {
  state.size = size
  state.page = 0
  state.loaded = false
  await loadActiveDetail(true)
}

/** 401 会立即清理 Token；其余错误只映射为不会泄露服务端细节的业务文案。 */
async function handleApiError(error: unknown): Promise<void> {
  if (error instanceof ApiError && error.code === 'UNAUTHORIZED') {
    auth.logout()
    await router.replace({
      name: 'login',
      query: { redirect: route.fullPath },
    })
    return
  }
  if (error instanceof ApiError && error.code === 'NOT_FOUND') {
    pageError.value = '运行记录不存在或当前租户无权访问'
    return
  }
  if (error instanceof ApiError && error.code === 'NETWORK_ERROR') {
    pageError.value = '暂时无法连接服务'
    return
  }
  pageError.value = '加载运行数据失败，请稍后重试'
}

/** 每五秒刷新当前 Run；定时器只在页面存活、开启自动刷新且 Run 未终态时存在。 */
function schedulePolling(): void {
  stopPolling()
  if (!autoRefresh.value || !run.value || isTerminal.value || streamConnected) {
    return
  }
  pollingTimer = window.setTimeout(async () => {
    await refreshWorkspace()
  }, 5_000)
}

/** 清理旧定时器，防止切换 Run 或离开页面后继续访问之前的租户资源。 */
function stopPolling(): void {
  if (pollingTimer !== null) {
    window.clearTimeout(pollingTimer)
    pollingTimer = null
  }
}

/**
 * 一次性释放 SSE、重连和轮询资源。AbortController 只存在于内存，
 * 页面切换、退出登录或终态到达后不会继续携带旧 Token 发起请求。
 */
function stopLiveUpdates(): void {
  streamConnected = false
  if (streamController !== null) {
    streamController.abort()
    streamController = null
  }
  if (streamReconnectTimer !== null) {
    window.clearTimeout(streamReconnectTimer)
    streamReconnectTimer = null
  }
  stopPolling()
}

/** 清空一个 Run 的全部页面状态，绝不在新 Run 下短暂展示上一条记录。 */
function resetWorkspace(): void {
  run.value = null
  currentStepNo.value = null
  pageError.value = ''
  activeTab.value = 'steps'
  resetPage(steps)
  resetPage(toolCalls)
  resetPage(states)
  resetPage(traces)
}

/** 将分页对象恢复为稳定的默认页。 */
function resetPage<T>(state: PageState<T>): void {
  state.items = []
  state.page = 0
  state.size = 20
  state.total = 0
  state.loading = false
  state.loaded = false
}

/** 创建四类详情共用的分页状态。 */
function createPageState<T>(): PageState<T> {
  return {
    items: [],
    page: 0,
    size: 20,
    total: 0,
    loading: false,
    loaded: false,
  }
}

/** 将 ISO 时间转换为当前浏览器区域格式，缺失时间显示短横线。 */
function formatDate(value: string | null): string {
  if (!value) {
    return '-'
  }
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString()
}

/** 将毫秒数转换为紧凑文本，保留接口中的 null 语义。 */
function formatDuration(value: number | null): string {
  return value === null ? '-' : `${value} ms`
}

/** 状态颜色只用于快速扫描，不改变后端状态值。 */
function statusTagType(status: string): 'success' | 'warning' | 'danger' | 'info' | 'primary' {
  if (status === 'SUCCEEDED') {
    return 'success'
  }
  if (['FAILED', 'CANCELED', 'TIMEOUT'].includes(status)) {
    return 'danger'
  }
  if (['WAITING_INPUT', 'WAITING_REVIEW', 'PAUSED'].includes(status)) {
    return 'warning'
  }
  if (['CREATED', 'QUEUED', 'PENDING'].includes(status)) {
    return 'info'
  }
  return 'primary'
}

/** 以格式化 JSON 展示后端已裁剪的 AgentState 或 Trace metadata。 */
function prettyJson(value: Record<string, unknown> | null): string {
  return value ? JSON.stringify(value, null, 2) : '-'
}
</script>

<template>
  <section class="run-workspace">
    <header class="page-heading">
      <div>
        <p class="section-label">运行中心</p>
        <h1>Run 状态与执行明细</h1>
      </div>
      <form class="run-lookup" @submit.prevent="openRun">
        <el-input
          v-model="runIdInput"
          aria-label="Run ID"
          placeholder="Run ID"
          maxlength="128"
          clearable
        />
        <el-button type="primary" native-type="submit">查询</el-button>
      </form>
    </header>

    <el-alert
      v-if="pageError"
      class="page-alert"
      :title="pageError"
      type="error"
      :closable="false"
      show-icon
    />

    <div v-if="!selectedRunId" class="workspace-empty">
      <strong>尚未选择运行记录</strong>
      <span>输入 Run ID 后查看当前状态和执行明细</span>
    </div>

    <el-skeleton v-else-if="runLoading" :rows="7" animated />

    <template v-else-if="run">
      <section class="run-summary" aria-label="Run 摘要">
        <div class="run-identity">
          <span class="summary-label">Run ID</span>
          <strong>{{ run.runId }}</strong>
        </div>
        <div>
          <span class="summary-label">状态</span>
          <el-tag :type="statusTagType(run.status)" effect="light">{{ run.status }}</el-tag>
        </div>
        <div>
          <span class="summary-label">Agent</span>
          <strong>#{{ run.agentId }} / {{ run.agentVersion }}</strong>
        </div>
        <div>
          <span class="summary-label">当前步骤</span>
          <strong>{{ currentStepNo ?? '-' }}</strong>
        </div>
        <div>
          <span class="summary-label">更新时间</span>
          <strong>{{ formatDate(run.updatedAt) }}</strong>
        </div>
        <div class="summary-actions">
          <el-switch
            v-model="autoRefresh"
            active-text="自动刷新"
            :disabled="isTerminal"
          />
          <el-button :loading="refreshing" @click="refreshWorkspace">刷新</el-button>
        </div>
      </section>

      <section class="detail-section">
        <el-tabs v-model="activeTab">
          <el-tab-pane label="步骤" name="steps">
            <el-table :data="steps.items" v-loading="steps.loading" row-key="stepNo">
              <el-table-column prop="stepNo" label="#" width="64" />
              <el-table-column prop="stepType" label="类型" width="120" />
              <el-table-column prop="stepName" label="步骤" min-width="180" show-overflow-tooltip />
              <el-table-column prop="toolCode" label="Tool" min-width="150">
                <template #default="{ row }">{{ row.toolCode || '-' }}</template>
              </el-table-column>
              <el-table-column label="依赖" width="100">
                <template #default="{ row }">
                  {{ row.dependsOn.length ? row.dependsOn.join(', ') : '-' }}
                </template>
              </el-table-column>
              <el-table-column label="状态" width="150">
                <template #default="{ row }">
                  <el-tag :type="statusTagType(row.status)" effect="plain">{{ row.status }}</el-tag>
                </template>
              </el-table-column>
              <el-table-column prop="retryCount" label="尝试" width="80" />
              <el-table-column label="开始时间" min-width="170">
                <template #default="{ row }">{{ formatDate(row.startedAt) }}</template>
              </el-table-column>
              <el-table-column label="完成时间" min-width="170">
                <template #default="{ row }">{{ formatDate(row.completedAt) }}</template>
              </el-table-column>
            </el-table>
            <div class="table-footer">
              <span>共 {{ steps.total }} 条</span>
              <el-pagination
                :current-page="steps.page + 1"
                :page-size="steps.size"
                :page-sizes="[20, 50, 100]"
                :total="steps.total"
                layout="sizes, prev, pager, next"
                @current-change="(page: number) => changePage(steps, page)"
                @size-change="(size: number) => changePageSize(steps, size)"
              />
            </div>
          </el-tab-pane>

          <el-tab-pane label="Tool Calls" name="toolCalls">
            <el-table :data="toolCalls.items" v-loading="toolCalls.loading" row-key="toolCallId">
              <el-table-column prop="toolCallId" label="ID" width="84" />
              <el-table-column prop="stepNo" label="步骤" width="80" />
              <el-table-column prop="toolCode" label="Tool" min-width="170" />
              <el-table-column prop="toolVersion" label="版本" width="110" />
              <el-table-column prop="attemptNo" label="尝试" width="80" />
              <el-table-column label="状态" width="150">
                <template #default="{ row }">
                  <el-tag :type="statusTagType(row.status)" effect="plain">{{ row.status }}</el-tag>
                </template>
              </el-table-column>
              <el-table-column prop="riskLevel" label="风险" width="100" />
              <el-table-column label="需审核" width="90">
                <template #default="{ row }">{{ row.reviewRequired ? '是' : '否' }}</template>
              </el-table-column>
              <el-table-column label="耗时" width="110">
                <template #default="{ row }">{{ formatDuration(row.durationMs) }}</template>
              </el-table-column>
              <el-table-column label="创建时间" min-width="170">
                <template #default="{ row }">{{ formatDate(row.createdAt) }}</template>
              </el-table-column>
            </el-table>
            <div class="table-footer">
              <span>共 {{ toolCalls.total }} 条</span>
              <el-pagination
                :current-page="toolCalls.page + 1"
                :page-size="toolCalls.size"
                :page-sizes="[20, 50, 100]"
                :total="toolCalls.total"
                layout="sizes, prev, pager, next"
                @current-change="(page: number) => changePage(toolCalls, page)"
                @size-change="(size: number) => changePageSize(toolCalls, size)"
              />
            </div>
          </el-tab-pane>

          <el-tab-pane label="AgentState" name="states">
            <el-table :data="states.items" v-loading="states.loading" row-key="snapshotId">
              <el-table-column type="expand">
                <template #default="{ row }">
                  <pre class="json-view">{{ prettyJson(row.state) }}</pre>
                </template>
              </el-table-column>
              <el-table-column prop="snapshotType" label="快照类型" min-width="190" />
              <el-table-column prop="stepNo" label="步骤" width="80" />
              <el-table-column prop="snapshotVersion" label="版本" width="80" />
              <el-table-column label="Run 状态" width="150">
                <template #default="{ row }">
                  <el-tag
                    v-if="typeof row.state.status === 'string'"
                    :type="statusTagType(row.state.status)"
                    effect="plain"
                  >
                    {{ row.state.status }}
                  </el-tag>
                  <span v-else>-</span>
                </template>
              </el-table-column>
              <el-table-column prop="snapshotId" label="Snapshot ID" min-width="240" show-overflow-tooltip />
              <el-table-column label="创建时间" min-width="170">
                <template #default="{ row }">{{ formatDate(row.createdAt) }}</template>
              </el-table-column>
            </el-table>
            <div class="table-footer">
              <span>共 {{ states.total }} 条</span>
              <el-pagination
                :current-page="states.page + 1"
                :page-size="states.size"
                :page-sizes="[20, 50, 100]"
                :total="states.total"
                layout="sizes, prev, pager, next"
                @current-change="(page: number) => changePage(states, page)"
                @size-change="(size: number) => changePageSize(states, size)"
              />
            </div>
          </el-tab-pane>

          <el-tab-pane label="Trace" name="traces">
            <el-table :data="traces.items" v-loading="traces.loading" row-key="spanId">
              <el-table-column type="expand">
                <template #default="{ row }">
                  <pre class="json-view">{{ prettyJson(row.metadata) }}</pre>
                </template>
              </el-table-column>
              <el-table-column prop="spanType" label="类型" width="130" />
              <el-table-column prop="spanName" label="名称" min-width="180" />
              <el-table-column label="状态" width="150">
                <template #default="{ row }">
                  <el-tag :type="statusTagType(row.status)" effect="plain">{{ row.status }}</el-tag>
                </template>
              </el-table-column>
              <el-table-column label="耗时" width="110">
                <template #default="{ row }">{{ formatDuration(row.durationMs) }}</template>
              </el-table-column>
              <el-table-column prop="spanId" label="Span ID" min-width="230" show-overflow-tooltip />
              <el-table-column label="创建时间" min-width="170">
                <template #default="{ row }">{{ formatDate(row.createdAt) }}</template>
              </el-table-column>
            </el-table>
            <div class="table-footer">
              <span>共 {{ traces.total }} 条</span>
              <el-pagination
                :current-page="traces.page + 1"
                :page-size="traces.size"
                :page-sizes="[20, 50, 100]"
                :total="traces.total"
                layout="sizes, prev, pager, next"
                @current-change="(page: number) => changePage(traces, page)"
                @size-change="(size: number) => changePageSize(traces, size)"
              />
            </div>
          </el-tab-pane>
        </el-tabs>
      </section>
    </template>
  </section>
</template>
