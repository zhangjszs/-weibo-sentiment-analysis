import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

// #156: exercise the actual auth wrappers, barrel and Axios interceptors.
// Only the transport adapter and UI/navigation dependencies are substituted.
vi.mock('element-plus', () => ({
  ElMessage: { success: vi.fn(), error: vi.fn(), warning: vi.fn() },
  ElLoading: { service: vi.fn(() => ({ close: vi.fn() })) },
}))
vi.mock('@/router', () => ({
  default: { currentRoute: { value: { fullPath: '/home' } }, replace: vi.fn() },
}))

import request from '@/api'
import { checkSession, extendSession, getUserInfo, login, logout, register } from '@/api/auth'
import { getAuthToken, setAuthToken } from '@/utils/authSession'

const profile = {
  id: 42,
  username: 'fixture-user',
  create_time: '2026-01-01 00:00:00',
  is_admin: false,
}
const claims = {
  user_id: 42,
  username: 'fixture-user',
  jti: 'fixture-jti',
  exp: 1800000000,
  iat: 1799996400,
}
const envelope = (msg, data) => ({
  code: 200,
  msg,
  timestamp: '2026-11-29T00:00:00+00:00',
  request_id: 'fixture-request',
  ...(data === undefined ? {} : { data }),
})

const cases = [
  {
    name: 'login',
    invoke: () => login('fixture-user', 'fixture-password'),
    method: 'post',
    url: '/api/auth/login',
    body: { username: 'fixture-user', password: 'fixture-password' },
    token: '',
    response: envelope('登录成功', { token: 'fixture-login-token', user: profile }),
  },
  {
    name: 'register',
    invoke: () => register('fixture-user', 'fixture-password', 'fixture-password'),
    method: 'post',
    url: '/api/auth/register',
    body: {
      username: 'fixture-user',
      password: 'fixture-password',
      confirmPassword: 'fixture-password',
    },
    token: '',
    response: envelope('注册成功'),
  },
  {
    name: 'logout',
    invoke: logout,
    method: 'post',
    url: '/api/auth/logout',
    token: 'fixture-session-token',
    response: envelope('success'),
  },
  {
    name: 'checkSession (authenticated)',
    invoke: checkSession,
    method: 'get',
    url: '/api/session/check',
    token: 'fixture-session-token',
    response: envelope('success', { authenticated: true, user: claims }),
  },
  {
    name: 'checkSession (anonymous)',
    invoke: checkSession,
    method: 'get',
    url: '/api/session/check',
    token: '',
    response: envelope('success', { authenticated: false, user: null }),
  },
  {
    name: 'extendSession',
    invoke: extendSession,
    method: 'post',
    url: '/api/session/extend',
    token: 'fixture-session-token',
    response: envelope('会话已成功延长', {
      extended: true,
      user: claims,
      token: 'fixture-refreshed-token',
    }),
  },
  {
    name: 'getUserInfo',
    invoke: getUserInfo,
    method: 'get',
    url: '/api/auth/me',
    token: 'fixture-session-token',
    response: envelope('success', {
      ...profile,
      nickname: 'Fixture',
      email: 'fixture@example.invalid',
      bio: null,
      avatar_color: '#2563EB',
    }),
  },
]

describe('auth API contracts via the shared request instance', () => {
  let originalAdapter
  let originalToken

  beforeEach(() => {
    originalAdapter = request.defaults.adapter
    originalToken = getAuthToken()
    vi.clearAllMocks()
  })

  afterEach(() => {
    request.defaults.adapter = originalAdapter
    setAuthToken(originalToken)
    vi.clearAllMocks()
  })

  it.each(cases)('$name', async ({ invoke, method, url, body, token, response }) => {
    setAuthToken(token)
    const adapter = vi.fn(async (config) => ({
      data: structuredClone(response),
      status: 200,
      statusText: 'OK',
      headers: {},
      config,
    }))
    request.defaults.adapter = adapter

    const result = await invoke()
    expect(adapter).toHaveBeenCalledTimes(1)
    const [config] = adapter.mock.calls[0]
    expect(config.method).toBe(method)
    expect(config.url).toBe(url)
    expect(config.withCredentials).toBe(true)
    expect(config.params).toBeUndefined()
    expect(config.headers.get('Authorization')).toBe(token ? `Bearer ${token}` : undefined)
    if (body === undefined) {
      expect(config.data).toBeUndefined()
    } else {
      expect(JSON.parse(config.data)).toStrictEqual(body)
    }

    expect(result.code).toBe(200)
    expect(result.msg).toBe(response.msg)
    expect(result.timestamp).toBe(response.timestamp)
    expect(result.request_id).toBe(response.request_id)
    expect(result).toStrictEqual(response)
    if (!Object.hasOwn(response, 'data')) {
      expect(result).not.toHaveProperty('data')
    } else {
      expect(result.data).toStrictEqual(response.data)
    }
  })
})
