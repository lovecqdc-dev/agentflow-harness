<script setup lang="ts">
import { computed } from 'vue'
import { useRouter } from 'vue-router'
import { useAuthSession } from '../auth/session'

const router = useRouter()
const auth = useAuthSession()
const roleLabel = computed(() => auth.state.user?.roles.join(' / ') || '-')

/** 清理当前标签页会话后回到登录页，浏览器历史中不保留受保护页面入口。 */
async function logout(): Promise<void> {
  auth.logout()
  await router.replace({ name: 'login' })
}
</script>

<template>
  <div class="app-shell">
    <aside class="app-sidebar">
      <router-link class="brand" to="/runs" aria-label="AgentFlow 运行中心">
        <span class="brand-mark">AF</span>
        <span>AgentFlow</span>
      </router-link>

      <nav class="primary-nav" aria-label="主导航">
        <router-link class="nav-link" to="/runs">运行中心</router-link>
      </nav>

      <div class="sidebar-context">
        <span class="context-label">当前租户</span>
        <strong>{{ auth.state.user?.tenantId }}</strong>
      </div>
    </aside>

    <div class="app-content">
      <header class="app-header">
        <div>
          <strong>{{ auth.state.user?.username }}</strong>
          <span class="user-role">{{ roleLabel }}</span>
        </div>
        <el-button text @click="logout">退出</el-button>
      </header>
      <main class="workspace">
        <router-view />
      </main>
    </div>
  </div>
</template>
