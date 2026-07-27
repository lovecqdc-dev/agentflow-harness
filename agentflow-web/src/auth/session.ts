import { readonly, reactive } from 'vue'
import { getCurrentUser, login as loginRequest, type CurrentUser } from '../api/auth'
import { setApiAccessToken } from '../api/client'

const TOKEN_STORAGE_KEY = 'agentflow.access-token'

interface AuthState {
  token: string | null
  user: CurrentUser | null
  ready: boolean
}

const initialToken = sessionStorage.getItem(TOKEN_STORAGE_KEY)
const state = reactive<AuthState>({
  token: initialToken,
  user: null,
  ready: false,
})
let restorePromise: Promise<boolean> | null = null

setApiAccessToken(initialToken)

/** 使用登录接口返回值建立当前标签页会话，不把密码保存到任何浏览器存储。 */
async function login(username: string, password: string): Promise<CurrentUser> {
  const result = await loginRequest(username, password)
  setSession(result.token, result.user)
  state.ready = true
  return result.user
}

/**
 * 页面刷新后从 sessionStorage 恢复 Token，并通过 /auth/me 重新确认用户和租户上下文。
 * 同时到达的多个路由守卫复用同一个请求，避免重复认证审计。
 */
async function restoreSession(): Promise<boolean> {
  if (state.ready) {
    return state.user !== null
  }
  if (!state.token) {
    state.ready = true
    return false
  }
  if (!restorePromise) {
    restorePromise = getCurrentUser()
      .then((user) => {
        state.user = user
        state.ready = true
        return true
      })
      .catch(() => {
        clearSession()
        state.ready = true
        return false
      })
      .finally(() => {
        restorePromise = null
      })
  }
  return restorePromise
}

/** 主动退出或收到 401 时清除内存及当前标签页中的 Token。 */
function clearSession(): void {
  sessionStorage.removeItem(TOKEN_STORAGE_KEY)
  state.token = null
  state.user = null
  setApiAccessToken(null)
}

/** 原子更新浏览器存储、API 客户端和响应式用户上下文。 */
function setSession(token: string, user: CurrentUser): void {
  sessionStorage.setItem(TOKEN_STORAGE_KEY, token)
  state.token = token
  state.user = user
  setApiAccessToken(token)
}

/** 暴露只读状态和受控会话操作，页面不能直接篡改 tenantId 或 roles。 */
export function useAuthSession() {
  return {
    state: readonly(state),
    login,
    restoreSession,
    logout: clearSession,
  }
}
