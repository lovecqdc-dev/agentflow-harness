import {
  apiEventStream,
  apiRequest,
  type ApiStreamEvent,
} from './client'

export interface AgentRun {
  runId: string
  agentId: number
  agentVersion: string
  status: string
  currentStepNo: number | null
  createdAt: string
  updatedAt: string
}

/** SSE 状态事件只包含页面实时刷新所需的最小 Run 字段。 */
export interface RunStatusEvent {
  runId: string
  status: string
  currentStepNo: number | null
  updatedAt: string
  terminal: boolean
}

/** 状态流调用选项；AbortSignal 用于切换 Run、退出登录和卸载页面时立即断开连接。 */
export interface RunStatusStreamOptions {
  signal: AbortSignal
  lastEventId?: string | null
  onOpen?: () => void
  onEvent: (event: ApiStreamEvent<RunStatusEvent>) => void
}

export interface DetailPage<T> {
  items: T[]
  page: number
  size: number
  total: number
}

export interface AgentStep {
  stepNo: number
  stepType: string
  stepName: string
  toolCode: string | null
  dependsOn: number[]
  required: boolean
  status: string
  retryCount: number
  failureReason: string | null
  startedAt: string | null
  completedAt: string | null
  createdAt: string
  updatedAt: string
}

export interface ToolCall {
  toolCallId: number
  stepNo: number | null
  toolCode: string
  toolVersion: string | null
  attemptNo: number
  status: string
  riskLevel: string | null
  reviewRequired: boolean
  durationMs: number | null
  failureReason: string | null
  createdAt: string
  updatedAt: string
}

export interface AgentStateSnapshot {
  snapshotId: string
  snapshotVersion: number
  stepNo: number | null
  snapshotType: string
  state: Record<string, unknown>
  createdAt: string
}

export interface TraceSpan {
  spanId: string
  parentSpanId: string | null
  spanType: string
  spanName: string
  status: string
  durationMs: number | null
  failureReason: string | null
  metadata: Record<string, unknown> | null
  createdAt: string
}

/** 查询当前租户可见的 Run 安全元数据。 */
export function getRun(runId: string): Promise<AgentRun> {
  return apiRequest<AgentRun>(`/runs/${encodeURIComponent(runId)}`)
}

/**
 * 建立当前 Run 的受认证状态流。调用方负责重连策略，底层客户端负责 SSE 分块解析和统一响应校验。
 */
export function streamRunEvents(
  runId: string,
  options: RunStatusStreamOptions,
): Promise<void> {
  return apiEventStream<RunStatusEvent>(
    `/runs/${encodeURIComponent(runId)}/events`,
    options,
  )
}

/** 查询不含步骤输入和 Planner 参数草稿的步骤页。 */
export function getRunSteps(
  runId: string,
  page: number,
  size: number,
): Promise<DetailPage<AgentStep>> {
  return getRunDetailPage(runId, 'steps', page, size)
}

/** 查询不含 Tool 原始输入输出、幂等键和租约字段的 Tool Call 页。 */
export function getRunToolCalls(
  runId: string,
  page: number,
  size: number,
): Promise<DetailPage<ToolCall>> {
  return getRunDetailPage(runId, 'tool-calls', page, size)
}

/** 查询 Runtime 生成的最小 AgentState 快照页。 */
export function getRunStateSnapshots(
  runId: string,
  page: number,
  size: number,
): Promise<DetailPage<AgentStateSnapshot>> {
  return getRunDetailPage(runId, 'state-snapshots', page, size)
}

/** 查询不含 input_json 的 Trace 时间线页。 */
export function getRunTraces(
  runId: string,
  page: number,
  size: number,
): Promise<DetailPage<TraceSpan>> {
  return getRunDetailPage(runId, 'traces', page, size)
}

/** 复用四类明细共同的 0 基分页参数。 */
function getRunDetailPage<T>(
  runId: string,
  resource: string,
  page: number,
  size: number,
): Promise<DetailPage<T>> {
  const query = new URLSearchParams({
    page: page.toString(),
    size: size.toString(),
  })
  return apiRequest<DetailPage<T>>(
    `/runs/${encodeURIComponent(runId)}/${resource}?${query.toString()}`,
  )
}
