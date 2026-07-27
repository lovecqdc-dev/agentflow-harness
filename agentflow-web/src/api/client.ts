/**
 * API 统一响应结构。前端只在 code 为 "0" 时读取 data，避免页面各自解释后端协议。
 */
export interface ApiEnvelope<T> {
  code: string
  message: string
  data: T | null
  traceId: string | null
}

/** 前端解析后的单个 SSE 业务事件，id 用于断线后请求最新状态时去重。 */
export interface ApiStreamEvent<T> {
  event: string
  id: string
  data: T
}

/** 建立受认证事件流时需要的回调和取消信号。 */
export interface ApiStreamOptions<T> {
  signal: AbortSignal
  lastEventId?: string | null
  onOpen?: () => void
  onEvent: (event: ApiStreamEvent<T>) => void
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
const maxStreamEventChars = 65_536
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

/**
 * 使用 fetch 读取受 JWT 保护的 text/event-stream。
 *
 * <p>浏览器原生 EventSource 不能设置 Authorization 请求头，因此这里显式复用内存 Token。
 * Token 不进入 URL、Last-Event-ID 或事件处理回调。服务端在建立流之前返回的 JSON 错误仍会
 * 转换成 ApiError，使页面可以统一处理 401、404、429 和 503。</p>
 */
export async function apiEventStream<T>(
  path: string,
  options: ApiStreamOptions<T>,
): Promise<void> {
  const headers = new Headers({
    // JSON 用于连接建立前的统一 401/404/429/503；成功响应仍由服务端明确返回事件流。
    Accept: 'text/event-stream, application/json',
    'Cache-Control': 'no-cache',
  })
  if (accessToken) {
    headers.set('Authorization', `Bearer ${accessToken}`)
  }
  if (options.lastEventId) {
    headers.set('Last-Event-ID', options.lastEventId)
  }

  let response: Response
  try {
    response = await fetch(`${apiBaseUrl}${normalizePath(path)}`, {
      method: 'GET',
      headers,
      credentials: 'same-origin',
      cache: 'no-store',
      signal: options.signal,
    })
  } catch (error) {
    if (options.signal.aborted) {
      throw error
    }
    throw new ApiError('NETWORK_ERROR', 0, 'Network request failed.')
  }

  if (!response.ok) {
    const envelope = await readEnvelope<T>(response)
    throw new ApiError(
      envelope.code || `HTTP_${response.status}`,
      response.status,
      envelope.message || 'Request failed.',
    )
  }
  const contentType = response.headers.get('Content-Type') ?? ''
  if (!contentType.toLowerCase().startsWith('text/event-stream')) {
    throw new ApiError('INVALID_STREAM_RESPONSE', response.status, 'Invalid stream response.')
  }
  if (!response.body) {
    throw new ApiError('INVALID_STREAM_RESPONSE', response.status, 'Missing stream body.')
  }

  options.onOpen?.()
  await consumeEventStream(response.body, response.status, options)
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

/**
 * 按 SSE 行协议增量解析网络分块。一个 JSON data 可以横跨任意 TCP 分块，
 * 因此不能对单个 reader.read() 的结果直接调用 JSON.parse。
 */
async function consumeEventStream<T>(
  body: ReadableStream<Uint8Array>,
  responseStatus: number,
  options: ApiStreamOptions<T>,
): Promise<void> {
  const reader = body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''
  let eventName = 'message'
  let eventId = options.lastEventId ?? ''
  let pendingEventId = eventId
  let dataLines: string[] = []

  /** 空行表示一个 SSE 事件结束；注释心跳因为没有 data，不触发业务回调。 */
  const dispatch = (): void => {
    if (dataLines.length > 0) {
      const rawData = dataLines.join('\n')
      let envelope: ApiEnvelope<T>
      try {
        envelope = JSON.parse(rawData) as ApiEnvelope<T>
      } catch {
        throw new ApiError('INVALID_STREAM_EVENT', responseStatus, 'Invalid stream event.')
      }
      if (envelope.code !== '0' || envelope.data === null) {
        throw new ApiError(
          envelope.code || 'INVALID_STREAM_EVENT',
          responseStatus,
          envelope.message || 'Stream event failed.',
        )
      }
      eventId = pendingEventId
      options.onEvent({
        event: eventName,
        id: eventId,
        data: envelope.data,
      })
    }
    eventName = 'message'
    pendingEventId = eventId
    dataLines = []
  }

  /** 解析单行字段；未知字段按 SSE 规范忽略，避免服务端未来扩展破坏旧前端。 */
  const consumeLine = (line: string): void => {
    if (line === '') {
      dispatch()
      return
    }
    if (line.startsWith(':')) {
      return
    }
    const separator = line.indexOf(':')
    const field = separator < 0 ? line : line.slice(0, separator)
    let value = separator < 0 ? '' : line.slice(separator + 1)
    if (value.startsWith(' ')) {
      value = value.slice(1)
    }
    if (field === 'event') {
      eventName = value
    } else if (field === 'id' && !value.includes('\0')) {
      pendingEventId = value
    } else if (field === 'data') {
      dataLines.push(value)
      if (dataLines.reduce((total, item) => total + item.length, 0) > maxStreamEventChars) {
        throw new ApiError('STREAM_EVENT_TOO_LARGE', responseStatus, 'Stream event is too large.')
      }
    }
  }

  try {
    while (true) {
      const { done, value } = await reader.read()
      if (done) {
        buffer += decoder.decode()
        break
      }
      buffer += decoder.decode(value, { stream: true })

      let newlineIndex = buffer.indexOf('\n')
      while (newlineIndex >= 0) {
        let line = buffer.slice(0, newlineIndex)
        buffer = buffer.slice(newlineIndex + 1)
        if (line.endsWith('\r')) {
          line = line.slice(0, -1)
        }
        consumeLine(line)
        newlineIndex = buffer.indexOf('\n')
      }
      if (buffer.length > maxStreamEventChars) {
        throw new ApiError('STREAM_EVENT_TOO_LARGE', responseStatus, 'Stream event is too large.')
      }
    }
    if (buffer.length > 0) {
      consumeLine(buffer.endsWith('\r') ? buffer.slice(0, -1) : buffer)
    }
    dispatch()
  } finally {
    reader.releaseLock()
  }
}
