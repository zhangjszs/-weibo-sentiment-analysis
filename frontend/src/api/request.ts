import axios, {
  type AxiosInstance,
  type AxiosRequestConfig,
  type AxiosResponse,
  type InternalAxiosRequestConfig,
} from 'axios'
import { ElMessage, ElLoading } from 'element-plus'
import { clearSessionState, getAuthToken } from '../utils/authSession'

export type RequestLoadingOptions = Parameters<typeof ElLoading.service>[0]

export interface RequestNavigation {
  getFullPath: () => string | undefined
  replace: (target: string) => Promise<unknown>
}

export interface ResponseEnvelope<T = unknown> {
  code: number
  msg?: string
  timestamp?: string
  request_id?: string
  data?: T
}

export interface RequestConfig<D = unknown, P = unknown> extends AxiosRequestConfig<D, P> {
  loadingOptions?: RequestLoadingOptions | false
  hideLoading?: boolean
}

interface InternalRequestConfig<D = unknown, P = unknown> extends InternalAxiosRequestConfig<D, P> {
  loadingOptions?: RequestLoadingOptions | false
  hideLoading?: boolean
  _loadingShown?: boolean
}

interface RequestErrorLike {
  config?: InternalRequestConfig
  response?: {
    status: number
    data?: {
      msg?: string
    }
  }
  request?: unknown
  code?: string
}

export interface RequestInstance extends Pick<
  AxiosInstance,
  'defaults' | 'interceptors' | 'getUri' | 'create'
> {
  <T = unknown, D = unknown, P = unknown>(config: RequestConfig<D, P>): Promise<ResponseEnvelope<T>>
  <T = unknown, D = unknown, P = unknown>(
    url: string,
    config?: RequestConfig<D, P>
  ): Promise<ResponseEnvelope<T>>
  request<T = unknown, D = unknown, P = unknown>(
    config: RequestConfig<D, P>
  ): Promise<ResponseEnvelope<T>>
  get<T = unknown, D = unknown, P = unknown>(
    url: string,
    config?: RequestConfig<D, P>
  ): Promise<ResponseEnvelope<T>>
  delete<T = unknown, D = unknown, P = unknown>(
    url: string,
    config?: RequestConfig<D, P>
  ): Promise<ResponseEnvelope<T>>
  head<T = unknown, D = unknown, P = unknown>(
    url: string,
    config?: RequestConfig<D, P>
  ): Promise<ResponseEnvelope<T>>
  options<T = unknown, D = unknown, P = unknown>(
    url: string,
    config?: RequestConfig<D, P>
  ): Promise<ResponseEnvelope<T>>
  post<T = unknown, D = unknown, P = unknown>(
    url: string,
    data?: D,
    config?: RequestConfig<D, P>
  ): Promise<ResponseEnvelope<T>>
  put<T = unknown, D = unknown, P = unknown>(
    url: string,
    data?: D,
    config?: RequestConfig<D, P>
  ): Promise<ResponseEnvelope<T>>
  patch<T = unknown, D = unknown, P = unknown>(
    url: string,
    data?: D,
    config?: RequestConfig<D, P>
  ): Promise<ResponseEnvelope<T>>
  postForm<T = unknown, D = unknown, P = unknown>(
    url: string,
    data?: D,
    config?: RequestConfig<D, P>
  ): Promise<ResponseEnvelope<T>>
  putForm<T = unknown, D = unknown, P = unknown>(
    url: string,
    data?: D,
    config?: RequestConfig<D, P>
  ): Promise<ResponseEnvelope<T>>
  patchForm<T = unknown, D = unknown, P = unknown>(
    url: string,
    data?: D,
    config?: RequestConfig<D, P>
  ): Promise<ResponseEnvelope<T>>
  query<T = unknown, D = unknown, P = unknown>(
    url: string,
    data?: D,
    config?: RequestConfig<D, P>
  ): Promise<ResponseEnvelope<T>>
}

type LoadingServiceInstance = ReturnType<typeof ElLoading.service>

// 加载状态管理
let loadingInstance: LoadingServiceInstance | null = null
let loadingCount = 0

const showLoading = (options: RequestLoadingOptions = {}): void => {
  if (loadingCount === 0) {
    loadingInstance = ElLoading.service({
      lock: false,
      text: options.text || '加载中...',
      background: 'rgba(248, 250, 252, 0.6)',
      ...options,
    })
  }
  loadingCount++
}

const hideLoading = (): void => {
  if (loadingCount > 0) {
    loadingCount--
  }
  if (loadingCount === 0 && loadingInstance) {
    loadingInstance.close()
    loadingInstance = null
  }
}

// 响应拦截器将成功路径解包为完整业务包络 ResponseEnvelope；
// Axios 1.20.0 的实例声明固定返回 AxiosResponse，因此在创建与响应拦截器注册两处边界桥接类型。
const request = axios.create({
  baseURL: '',
  timeout: 30000,
  withCredentials: true,
  headers: {
    'Content-Type': 'application/json',
  },
}) as unknown as RequestInstance

let requestNavigation: RequestNavigation | null = null

export const configureRequestNavigation = (navigation: RequestNavigation | null): void => {
  requestNavigation = navigation
}

let redirectingToLogin = false
const forceLogoutAndRedirect = (): void => {
  if (redirectingToLogin) return
  clearSessionState()
  if (!requestNavigation) {
    console.error('[request] 导航尚未装配，无法执行 401 登录跳转；请先在入口装配导航回调')
    return
  }
  redirectingToLogin = true
  const target = requestNavigation.getFullPath() || '/home'
  requestNavigation.replace(`/login?redirect=${encodeURIComponent(target)}`).finally(() => {
    redirectingToLogin = false
  })
}

// 请求拦截器
request.interceptors.request.use(
  (config: InternalRequestConfig) => {
    const token = getAuthToken()
    if (token) {
      config.headers['Authorization'] = `Bearer ${token}`
    }

    const loadingOptions = config.loadingOptions
    // 显式传了 loadingOptions（如 { text: '加载中' }）即展示全局 loading，
    // 不再要求 fullscreen === true——全仓没有任何调用方传过该字段，导致
    // ElLoading 永不触发（#19）。不传 loadingOptions 或传 false 仍静默。
    const shouldShowLoading = !config.hideLoading && loadingOptions

    if (shouldShowLoading) {
      // 标记到本次请求的 config 上：hide 只由真正展示过 loading 的请求触发，
      // 否则并发下未展示的请求会偷减计数，把别人的 loading 提前关掉或漏关。
      config._loadingShown = true
      showLoading(shouldShowLoading)
    }

    return config
  },
  (error: RequestErrorLike) => {
    if (error?.config?._loadingShown) hideLoading()
    return Promise.reject(error)
  }
)

// 响应拦截器
request.interceptors.response.use(
  (response: AxiosResponse<ResponseEnvelope>) => {
    const config = response.config as InternalRequestConfig | undefined
    if (config?._loadingShown) hideLoading()
    const res = response.data

    // 成功：2xx 包络直接透出（含 201 Created / 202 Accepted），调用方按 res.code 分流。
    // 后端包络 code 与 HTTP 状态对齐：alert 创建→201、ML 异步任务→202。
    if (res.code >= 200 && res.code < 300) {
      return res as unknown as AxiosResponse
    }

    // 业务冲突（409，如爬虫任务运行中）：不弹全局错误，由调用方按 res.code 分支处理。
    if (res.code === 409) {
      return res as unknown as AxiosResponse
    }
    // 业务错误处理
    const errorMsg = res.msg || '请求失败'

    // 根据错误码处理
    switch (res.code) {
      case 401:
        ElMessage.warning('登录已过期，请重新登录')
        forceLogoutAndRedirect()
        break
      case 403:
        ElMessage.error('没有权限访问该资源')
        break
      case 404:
        ElMessage.error('请求的资源不存在')
        break
      case 500:
        ElMessage.error('服务器内部错误，请稍后重试')
        break
      default:
        ElMessage.error(errorMsg)
    }

    return Promise.reject(new Error(errorMsg))
  },
  (error: RequestErrorLike) => {
    if (error?.config?._loadingShown) hideLoading()

    // 网络错误处理
    if (error.response) {
      const { status, data } = error.response
      switch (status) {
        case 401:
          ElMessage.warning('登录已过期，请重新登录')
          forceLogoutAndRedirect()
          break
        case 403:
          ElMessage.error('没有权限访问')
          break
        case 404:
          ElMessage.error('请求的资源不存在')
          break
        case 408:
          ElMessage.error('请求超时，请检查网络连接')
          break
        case 500:
          ElMessage.error('服务器错误，请稍后重试')
          break
        case 502:
          ElMessage.error('网关错误，请稍后重试')
          break
        case 503:
          ElMessage.error('服务暂时不可用，请稍后重试')
          break
        default:
          ElMessage.error(data?.msg || `请求失败 (${status})`)
      }
    } else if (error.request) {
      // 请求已发送但没有收到响应
      if (error.code === 'ECONNABORTED') {
        ElMessage.error('请求超时，请检查网络连接')
      } else {
        ElMessage.error('网络错误，请检查网络连接')
      }
    } else {
      // 请求配置错误
      ElMessage.error('请求配置错误')
    }

    return Promise.reject(error)
  }
)

// 封装请求方法
export const http = {
  get<T = unknown, D = unknown, P = unknown>(
    url: string,
    config: RequestConfig<D, P> = {}
  ): Promise<ResponseEnvelope<T>> {
    return request.get<T, D, P>(url, config)
  },

  post<T = unknown, D = unknown, P = unknown>(
    url: string,
    data?: D,
    config: RequestConfig<D, P> = {}
  ): Promise<ResponseEnvelope<T>> {
    return request.post<T, D, P>(url, data, config)
  },

  put<T = unknown, D = unknown, P = unknown>(
    url: string,
    data?: D,
    config: RequestConfig<D, P> = {}
  ): Promise<ResponseEnvelope<T>> {
    return request.put<T, D, P>(url, data, config)
  },

  delete<T = unknown, D = unknown, P = unknown>(
    url: string,
    config: RequestConfig<D, P> = {}
  ): Promise<ResponseEnvelope<T>> {
    return request.delete<T, D, P>(url, config)
  },

  // 带加载提示的请求
  request<T = unknown, D = unknown, P = unknown>(
    config: RequestConfig<D, P>
  ): Promise<ResponseEnvelope<T>> {
    return request<T, D, P>(config)
  },
}

export default request
