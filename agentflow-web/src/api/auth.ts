import { apiRequest } from './client'

/** 当前用户上下文完全来自后端校验后的 JWT，不由前端自行解析或拼装。 */
export interface CurrentUser {
  userId: string
  username: string
  tenantId: string
  roles: string[]
}

export interface LoginResponse {
  token: string
  user: CurrentUser
}

/** 使用用户名和密码建立认证会话；调用方负责在成功后保存返回的 Token。 */
export function login(username: string, password: string): Promise<LoginResponse> {
  return apiRequest<LoginResponse>('/auth/login', {
    method: 'POST',
    body: JSON.stringify({ username, password }),
  })
}

/** 让后端重新确认 Token 有效性，并返回可信的当前用户及租户上下文。 */
export function getCurrentUser(): Promise<CurrentUser> {
  return apiRequest<CurrentUser>('/auth/me')
}
