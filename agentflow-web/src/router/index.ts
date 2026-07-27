import { createRouter, createWebHistory } from 'vue-router'
import { useAuthSession } from '../auth/session'

const router = createRouter({
  history: createWebHistory(),
  routes: [
    {
      path: '/login',
      name: 'login',
      component: () => import('../views/LoginView.vue'),
      meta: { guestOnly: true },
    },
    {
      path: '/',
      component: () => import('../layouts/AppShell.vue'),
      meta: { requiresAuth: true },
      children: [
        { path: '', redirect: '/runs' },
        {
          path: 'runs',
          name: 'runs',
          component: () => import('../views/RunWorkspaceView.vue'),
        },
        {
          path: 'runs/:runId',
          name: 'run-detail',
          component: () => import('../views/RunWorkspaceView.vue'),
        },
      ],
    },
    { path: '/:pathMatch(.*)*', redirect: '/runs' },
  ],
})

/**
 * 每次进入受保护页面前恢复并验证会话。重定向参数只保存站内完整路径，
 * 登录页会再次校验该路径，不能借此跳转到外部地址。
 */
router.beforeEach(async (to) => {
  const auth = useAuthSession()
  const authenticated = await auth.restoreSession()
  if (to.meta.requiresAuth && !authenticated) {
    return {
      name: 'login',
      query: { redirect: to.fullPath },
    }
  }
  if (to.meta.guestOnly && authenticated) {
    return { name: 'runs' }
  }
  return true
})

export default router
