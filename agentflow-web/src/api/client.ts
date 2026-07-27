/**
 * API 统一响应结构。前端只在 code 为 "0" 时读取 data，避免页面各自解释后端协议。
 */
export interface ApiEnvelope<T> {
  code: string
  message: string
  data: T | null
  traceId: string | null
}

/**
 * 携带稳定错误码和 HTTP 状态，页面可据此显示受控文案，不能直接展示未知服务端异常正文。
 */
export class ApiError extends Error {
  constructor(
    public readonly code: string,
    public readonly status: number,
    message: string,
  ) {
    super(message)
    this.name = 'ApiError'
  }
}

const apiBaseUrl = (import.meta.env.VITE_API_BASE_URL ?? '/api').replace(/\/$/, '')
let accessToken: string | null = null

/** 更新内存中的 Bearer Token；持久化策略由认证会话模块单独负责。 */
export function setApiAccessToken(token: string | null): void {
  accessToken = token
}

/**
 * 发送同源 JSON 请求并解析统一响应。Token 只进入 Authorization 请求头，不进入 URL 或日志。
 */
export async function apiRequest<T>(
  path: string,
  options: RequestInit = {},
): Promise<T> {
  const headers = new Headers(options.headers)
  headers.set('Accept', 'application/json')
  if (options.body !== undefined && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json')
  }
  if (accessToken) {
    headers.set('Authorization', `Bearer ${accessToken}`)
  }

  let response: Response
  try {
    response = await fetch(`${apiBaseUrl}${normalizePath(path)}`, {
      ...options,
      headers,
      credentials: 'same-origin',
    })
  } catch {
    throw new ApiError('NETWORK_ERROR', 0, 'Network request failed.')
  }

  const envelope = await readEnvelope<T>(response)
  if (!response.ok || envelope.code !== '0' || envelope.data === null) {
    throw new ApiError(
      envelope.code || `HTTP_${response.status}`,
      response.status,
      envelope.message || 'Request failed.',
    )
  }
  return envelope.data
}

/** 规范化相对 API 路径，防止调用点遗漏开头斜杠。 */
function normalizePath(path: string): string {
  return path.startsWith('/') ? path : `/${path}`
}

/**
 * 即使代理返回非 JSON 错误页，也转换成固定错误对象，避免把 Nginx 或服务内部正文渲染到页面。
 */
async function readEnvelope<T>(response: Response): Promise<ApiEnvelope<T>> {
  try {
    return await response.json() as ApiEnvelope<T>
  } catch {
    return {
      code: `HTTP_${response.status}`,
      message: 'Invalid server response.',
      data: null,
      traceId: null,
    }
  }
}
