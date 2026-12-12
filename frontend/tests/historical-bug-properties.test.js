import { describe, it, expect, vi, beforeEach } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import fc from 'fast-check'
import { readFileSync, existsSync } from 'node:fs'
import { join } from 'node:path'

/**
 * Historical frontend bug -> property-based & stateful tests (fast-check).
 *
 * Traces back to real frontend bugs fixed in Git history / GitHub Issues:
 * - BUG-14 (#52, d968188): BigScreen visualMap.max NaN/-Infinity crash on empty/zero data
 * - BUG-15 (#18 47c3ccf, #19 bea77b8): Envelope 2xx acceptance & concurrent loading symmetry
 * - BUG-16 (#20 795bb80): TabsStore state machine invariants & logout persistence reset
 * - BUG-17 (utils/index.ts): Formatting robustness under arbitrary inputs
 */

vi.mock('element-plus', () => ({
  ElMessage: { success: vi.fn(), error: vi.fn(), warning: vi.fn() },
  ElLoading: { service: vi.fn(() => ({ close: vi.fn() })) },
}))

import { ElLoading } from 'element-plus'
import request, { configureRequestNavigation } from '@/api/request'
import { resolveVisualMapMax } from '@/composables/useBigScreen'
import { useTabsStore } from '@/stores/tabs'
import {
  formatNumber,
  isEmpty,
  formatDuration,
  formatTime,
  formatLocalDate,
  formatLocalMonthDay,
  getLogLevel,
} from '@/utils'

beforeEach(() => {
  vi.clearAllMocks()
  localStorage.clear()
  setActivePinia(createPinia())
  configureRequestNavigation({
    getFullPath: () => '/home',
    replace: vi.fn(() => Promise.resolve()),
  })
})

describe('BUG-14 (#52): resolveVisualMapMax properties', () => {
  it('always returns a finite number >= 1 and >= max(values) for any finite dataset', () => {
    fc.assert(
      fc.property(
        fc.array(
          fc.record({
            name: fc.string({ minLength: 1, maxLength: 10 }),
            value: fc.double({ min: -1e6, max: 1e9, noNaN: true, noDefaultInfinity: true }),
          }),
          { maxLength: 50 }
        ),
        (regionData) => {
          const maxVal = resolveVisualMapMax(regionData)
          expect(Number.isFinite(maxVal)).toBe(true)
          expect(maxVal).toBeGreaterThanOrEqual(1)
          if (regionData.length === 0) {
            expect(maxVal).toBe(1000)
          } else {
            for (const item of regionData) {
              expect(maxVal).toBeGreaterThanOrEqual(item.value)
            }
          }
        }
      ),
      { numRuns: 100, endOnFailure: true }
    )
  })
})

describe('BUG-15 (#18 / #19): response envelope & concurrent loading symmetry', () => {
  it('accepts all 2xx envelope codes and rejects non-2xx business codes', async () => {
    await fc.assert(
      fc.asyncProperty(
        fc.integer({ min: 100, max: 599 }).filter((c) => c !== 401),
        async (code) => {
          const adapter = (config) =>
            Promise.resolve({
              data: { code, msg: `code-${code}`, data: { ok: true } },
              status: 200,
              statusText: 'OK',
              headers: {},
              config,
            })

          if ((code >= 200 && code < 300) || code === 409) {
            const res = await request.get('/api/prop-envelope', { adapter })
            expect(res.code).toBe(code)
          } else {
            await expect(request.get('/api/prop-envelope', { adapter })).rejects.toBeTruthy()
          }
        }
      ),
      { numRuns: 40 }
    )
  })

  it('maintains strict loading open/close symmetry under arbitrary concurrent batches', async () => {
    await fc.assert(
      fc.asyncProperty(
        fc.array(
          fc.record({
            showLoading: fc.boolean(),
            hideLoading: fc.boolean(),
            succeeds: fc.boolean(),
          }),
          { minLength: 1, maxLength: 10 }
        ),
        async (batch) => {
          vi.clearAllMocks()

          const promises = batch.map((item, idx) => {
            const adapter = (config) =>
              item.succeeds
                ? Promise.resolve({
                    data: { code: 200, msg: 'ok', data: { idx } },
                    status: 200,
                    statusText: 'OK',
                    headers: {},
                    config,
                  })
                : Promise.resolve({
                    data: { code: 500, msg: 'err', data: null },
                    status: 200,
                    statusText: 'OK',
                    headers: {},
                    config,
                  })

            const opts = { adapter }
            if (item.showLoading) opts.loadingOptions = { text: `req-${idx}` }
            if (item.hideLoading) opts.hideLoading = true
            return request.get(`/api/batch/${idx}`, opts).catch(() => null)
          })

          await Promise.all(promises)

          const opened = ElLoading.service.mock.calls.length
          const totalClosed = ElLoading.service.mock.results.reduce(
            (acc, r) => acc + r.value.close.mock.calls.length,
            0
          )

          const anyShown = batch.some((b) => b.showLoading && !b.hideLoading)
          if (anyShown) {
            expect(opened).toBeGreaterThanOrEqual(1)
            expect(totalClosed).toBe(opened)
          } else {
            expect(opened).toBe(0)
            expect(totalClosed).toBe(0)
          }
        }
      ),
      { numRuns: 40 }
    )
  })
})

describe('BUG-16 (#20): useTabsStore state machine invariants', () => {
  const tabNameArb = fc.constantFrom('Article', 'Sentiment', 'Comment', 'Report', 'Tasks', 'Alert')
  const actionArb = fc.oneof(
    fc.record({ type: fc.constant('add'), name: tabNameArb }),
    fc.record({ type: fc.constant('remove'), name: tabNameArb }),
    fc.record({ type: fc.constant('closeOthers'), name: tabNameArb }),
    fc.record({ type: fc.constant('closeAll') }),
    fc.record({ type: fc.constant('reset') })
  )

  it('preserves uniqueness, Home tab presence, and valid activeTab across random action sequences', () => {
    fc.assert(
      fc.property(fc.array(actionArb, { minLength: 1, maxLength: 30 }), (actions) => {
        localStorage.clear()
        setActivePinia(createPinia())
        const store = useTabsStore()

        for (const act of actions) {
          if (act.type === 'add') {
            store.addTab({
              name: act.name,
              path: `/${act.name.toLowerCase()}`,
              meta: { title: act.name },
            })
          } else if (act.type === 'remove') {
            store.closeTab(act.name)
          } else if (act.type === 'closeOthers') {
            store.closeOtherTabs(act.name)
          } else if (act.type === 'closeAll') {
            store.closeAllTabs()
          } else if (act.type === 'reset') {
            store.resetTabs()
          }

          // Invariant 1: No duplicate tab names
          const names = store.tabs.map((t) => t.name)
          expect(new Set(names).size).toBe(names.length)

          // Invariant 2: Home tab is always present and non-closable
          const home = store.tabs.find((t) => t.name === 'Home')
          expect(home).toBeDefined()
          expect(home.closable).toBe(false)

          // Invariant 3: activeTab always points to an existing tab
          expect(names).toContain(store.activeTab)

          // Invariant 4: resetTabs leaves only Home and cleans stale persisted state
          if (act.type === 'reset') {
            expect(store.tabs).toHaveLength(1)
            expect(store.activeTab).toBe('Home')
          }
        }
      }),
      { numRuns: 60, endOnFailure: true }
    )
  })
})

describe('BUG-17: utility formatting invariants', () => {
  it('formatNumber never throws or emits NaN/undefined on valid numbers', () => {
    fc.assert(
      fc.property(fc.integer({ min: 0, max: 1e12 }), (val) => {
        const out = formatNumber(val)
        expect(typeof out).toBe('string')
        expect(out).not.toContain('NaN')
        expect(out).not.toContain('undefined')
      }),
      { numRuns: 100 }
    )
  })

  it('isEmpty is consistent for empty vs non-empty strings and arrays', () => {
    fc.assert(
      fc.property(fc.array(fc.integer(), { maxLength: 10 }), (arr) => {
        expect(isEmpty(arr)).toBe(arr.length === 0)
      }),
      { numRuns: 50 }
    )
  })
})

// ---------------------------------------------------------------------------
// BUG-33 (#20, bfb0bff): SW must never intercept/cache authenticated API traffic
// ---------------------------------------------------------------------------
describe('BUG-33 (#20): service worker fetch predicate', () => {
  const loadSw = () => {
    // jsdom 环境的 URL 基底非 file scheme，改用 cwd 定位（vitest 在 frontend/ 下运行）
    const direct = join(process.cwd(), 'public', 'sw.js')
    const swPath = existsSync(direct) ? direct : join(process.cwd(), 'frontend', 'public', 'sw.js')
    const source = readFileSync(swPath, 'utf8')
    const handlers = {}
    const cacheStore = { put: vi.fn(), addAll: vi.fn(async () => {}) }
    const cachesMock = {
      open: vi.fn(async () => cacheStore),
      match: vi.fn(async () => undefined),
      keys: vi.fn(async () => []),
      delete: vi.fn(async () => true),
    }
    const fetchMock = vi.fn(async () => ({ ok: true, clone: () => ({}) }))
    const selfMock = {
      addEventListener: (name, fn) => {
        handlers[name] = fn
      },
      skipWaiting: vi.fn(),
      clients: { claim: vi.fn() },
      registration: { showNotification: vi.fn() },
    }
    new Function('self', 'caches', 'fetch', source)(selfMock, cachesMock, fetchMock)
    return { handlers, cachesMock, fetchMock, cacheStore }
  }

  const dispatchFetch = (handlers, { pathname, method = 'GET', mode = 'cors' }) => {
    let responded = null
    handlers.fetch({
      request: { url: `http://localhost:3000${pathname}`, method, mode },
      respondWith: (p) => {
        responded = p
      },
      waitUntil: vi.fn(),
    })
    return responded
  }

  it('never respondsWith for /api/* or /socket.io/*, any method; responds for other GETs', () => {
    const { handlers } = loadSw()
    fc.assert(
      fc.property(
        fc.record({
          prefix: fc.constantFrom('/api/', '/socket.io/', '/static/', '/assets/', '/'),
          segments: fc.array(fc.stringMatching(/^[a-z][a-z0-9_-]{0,8}$/), { maxLength: 3 }),
          method: fc.constantFrom('GET', 'POST', 'PUT', 'DELETE'),
        }),
        ({ prefix, segments, method }) => {
          const pathname = prefix + segments.join('/')
          const responded = dispatchFetch(handlers, { pathname, method })
          const isPrivate = pathname.startsWith('/api/') || pathname.startsWith('/socket.io/')
          if (isPrivate || method !== 'GET') {
            expect(responded).toBeNull()
          } else {
            expect(responded).not.toBeNull()
          }
        }
      ),
      { numRuns: 80 }
    )
  })

  it('offline navigation falls back to cached index.html; successful GET is cached', async () => {
    const { handlers, cachesMock, fetchMock, cacheStore } = loadSw()
    const shell = { __shell: true }
    cachesMock.match.mockImplementation(async (req) => (req === '/index.html' ? shell : undefined))
    fetchMock.mockRejectedValue(new Error('offline'))
    const p = dispatchFetch(handlers, { pathname: '/some/route', mode: 'navigate' })
    await expect(p).resolves.toBe(shell)

    fetchMock.mockResolvedValue({ ok: true, clone: () => ({}) })
    cachesMock.match.mockResolvedValue(undefined)
    const p2 = dispatchFetch(handlers, { pathname: '/assets/app.js' })
    await p2
    expect(cacheStore.put).toHaveBeenCalled()
  })

  it('authenticated /api/auth/me is never cached even when online', async () => {
    const { handlers, fetchMock, cacheStore } = loadSw()
    const responded = dispatchFetch(handlers, { pathname: '/api/auth/me' })
    expect(responded).toBeNull()
    expect(fetchMock).not.toHaveBeenCalled()
    expect(cacheStore.put).not.toHaveBeenCalled()
  })
})

// ---------------------------------------------------------------------------
// BUG-34 (#150): arbitrary mixed 401 batches navigate exactly once, then re-arm
// ---------------------------------------------------------------------------
describe('BUG-34 (#150): mixed 401 batch property', () => {
  it('∀ batch size/order: at most one login navigation while pending, re-arms after settle', async () => {
    await fc.assert(
      fc.asyncProperty(
        fc.array(
          fc.record({
            kind: fc.constantFrom('business', 'http'),
            delay: fc.integer({ min: 0, max: 3 }),
          }),
          { minLength: 1, maxLength: 6 }
        ),
        async (batch) => {
          let resolveNav
          const navPromise = new Promise((resolve) => {
            resolveNav = resolve
          })
          const replaceMock = vi.fn(() => navPromise)
          configureRequestNavigation({
            getFullPath: () => '/target?x=1',
            replace: (target) => replaceMock(target),
          })
          const tick = () => new Promise((r) => setTimeout(r, 0))
          const wait = () => new Promise((r) => setTimeout(r, 1))
          const instruments = batch.map((item, idx) => {
            if (item.kind === 'business') {
              return request
                .get(`/api/prop401/${idx}`, {
                  adapter: async (config) => {
                    await wait()
                    return {
                      data: { code: 401, msg: `biz-${idx}`, data: null },
                      status: 200,
                      statusText: 'OK',
                      headers: {},
                      config,
                    }
                  },
                })
                .catch(() => null)
            }
            const original = new Error(`http-401-${idx}`)
            original.response = { status: 401, data: { msg: `http-${idx}` }, headers: {} }
            original.request = {}
            return request
              .get(`/api/prop401/${idx}`, {
                adapter: async (config) => {
                  original.config = config
                  await wait()
                  throw original
                },
              })
              .catch(() => null)
          })
          await Promise.all(instruments)
          expect(replaceMock).toHaveBeenCalledExactlyOnceWith('/login?redirect=%2Ftarget%3Fx%3D1')
          resolveNav()
          await navPromise
          await tick()
          replaceMock.mockImplementation(() => Promise.resolve())
          await request
            .get('/api/prop401/again', {
              adapter: (config) =>
                Promise.resolve({
                  data: { code: 401, msg: 'again', data: null },
                  status: 200,
                  statusText: 'OK',
                  headers: {},
                  config,
                }),
            })
            .catch(() => null)
          expect(replaceMock).toHaveBeenCalledTimes(2)
        }
      ),
      { numRuns: 20 }
    )
  })
})

// ---------------------------------------------------------------------------
// BUG-35 (#52, d968188): resolveVisualMapMax totality incl. poisoned values
// ---------------------------------------------------------------------------
describe('BUG-35 (#52): resolveVisualMapMax poisoned-value totality', () => {
  it('∀ arrays incl. NaN/Infinity/null/string values: finite return, exact max over finite values', () => {
    const valueArb = fc.oneof(
      fc.double(),
      fc.constant(NaN),
      fc.constant(Infinity),
      fc.constant(-Infinity),
      fc.constant(null),
      fc.constant(undefined),
      fc.string({ maxLength: 6 })
    )
    fc.assert(
      fc.property(
        fc.array(
          fc.oneof(
            fc.record({ name: fc.string({ minLength: 1, maxLength: 6 }), value: valueArb }),
            fc.constant(null)
          ),
          { maxLength: 20 }
        ),
        (regionData) => {
          const maxVal = resolveVisualMapMax(regionData)
          expect(Number.isFinite(maxVal)).toBe(true)
          expect(maxVal).toBeGreaterThanOrEqual(1)
          const finite = regionData.map((d) => d?.value).filter((v) => Number.isFinite(v))
          if (finite.length === 0) {
            expect(maxVal).toBe(1000)
          } else {
            expect(maxVal).toBe(Math.max(...finite, 1))
          }
        }
      ),
      { numRuns: 100 }
    )
    expect(resolveVisualMapMax(undefined)).toBe(1000)
    expect(resolveVisualMapMax(null)).toBe(1000)
  })
})

// ---------------------------------------------------------------------------
// BUG-36 (#74/#86): formatter totality outside the valid domain
// ---------------------------------------------------------------------------
describe('BUG-36 (#74/#86): formatter totality', () => {
  it('formatNumber never leaks NaN/Infinity/undefined for arbitrary doubles', () => {
    fc.assert(
      fc.property(
        fc.record({
          value: fc.oneof(fc.double(), fc.constant(null), fc.constant(undefined)),
          decimals: fc.integer({ min: 0, max: 4 }),
          compact: fc.oneof(fc.constant(undefined), fc.constant({ compact: 'wk' })),
        }),
        ({ value, decimals, compact }) => {
          const out = compact
            ? formatNumber(value, decimals, compact)
            : formatNumber(value, decimals)
          expect(typeof out).toBe('string')
          expect(out).not.toContain('NaN')
          expect(out).not.toContain('Infinity')
          expect(out).not.toContain('undefined')
          if (value === null || value === undefined || !Number.isFinite(value)) {
            expect(out).toBe('-')
          }
        }
      ),
      { numRuns: 80 }
    )
  })

  it('formatDuration finite-guarded with exact ms/s oracle for finite inputs', () => {
    fc.assert(
      fc.property(
        fc.oneof(
          fc.double(),
          fc.string({ maxLength: 14 }),
          fc.constant(null),
          fc.constant(undefined)
        ),
        (seconds) => {
          const out = formatDuration(seconds)
          expect(out).not.toContain('NaN')
          expect(out).not.toContain('Infinity')
          if (seconds == null || !Number.isFinite(Number(seconds)) || Number(seconds) < 0) {
            expect(out).toBe('-')
          } else {
            const v = Number(seconds)
            expect(out).toBe(v < 1 ? `${Math.round(v * 1000)} ms` : `${v.toFixed(3)} s`)
          }
        }
      ),
      { numRuns: 80 }
    )
  })

  it('date formatters never emit literal Invalid Date', () => {
    const inputArb = fc.oneof(
      fc.date(),
      fc.integer({ min: -(10 ** 13), max: 2 * 10 ** 13 }),
      fc.string({ maxLength: 24 }),
      fc.constant(null),
      fc.constant(undefined),
      fc.constant('')
    )
    fc.assert(
      fc.property(inputArb, (value) => {
        const asDate = value ? new Date(value) : null
        const valid = asDate !== null && !Number.isNaN(asDate.getTime())
        const local = formatLocalDate(value)
        const monthDay = formatLocalMonthDay(value)
        const time = formatTime(value)
        for (const out of [local, monthDay, time]) {
          expect(String(out)).not.toContain('Invalid Date')
        }
        if (!value || !valid) {
          expect(local).toBe('-')
          expect(monthDay).toBe('')
          expect(time).toBe('')
        }
      }),
      { numRuns: 80 }
    )
  })

  it('getLogLevel precedence ERROR/CRITICAL > WARNING > INFO > debug', () => {
    fc.assert(
      fc.property(
        fc.array(fc.constantFrom('ERROR', 'CRITICAL', 'WARNING', 'INFO', 'DEBUG', 'noise'), {
          maxLength: 8,
        }),
        (tokens) => {
          const line = tokens.join(' | ')
          const expected = tokens.some((t) => t === 'ERROR' || t === 'CRITICAL')
            ? 'log-error'
            : tokens.includes('WARNING')
              ? 'log-warn'
              : tokens.includes('INFO')
                ? 'log-info'
                : 'log-debug'
          expect(getLogLevel(line)).toBe(expected)
        }
      ),
      { numRuns: 60 }
    )
  })
})

// ---------------------------------------------------------------------------
// BUG-37 (#20, 795bb80): tabs store normalizes corrupt persisted snapshots
// ---------------------------------------------------------------------------
describe('BUG-37 (#20): tabs persisted-state normalization', () => {
  it('∀ seeded snapshots: unique names, Home first & unclosable, activeTab valid', () => {
    const entryArb = fc.oneof(
      fc.record({
        name: fc.oneof(
          fc.constantFrom('Home', 'Article', 'Sentiment', 'Report'),
          fc.string({ maxLength: 6 })
        ),
        closable: fc.boolean(),
        title: fc.string({ maxLength: 8 }),
        path: fc.string({ maxLength: 10 }),
        icon: fc.constant(null),
      }),
      fc.constant(null),
      fc.record({ nope: fc.integer() }),
      fc.string({ maxLength: 6 })
    )
    fc.assert(
      fc.property(
        fc.array(entryArb, { maxLength: 8 }),
        fc.constantFrom('Home', 'Article', 'Ghost', ''),
        (entries, active) => {
          localStorage.clear()
          setActivePinia(createPinia())
          localStorage.setItem('weibo_tabs', JSON.stringify(entries))
          localStorage.setItem('weibo_active_tab', active)
          const store = useTabsStore()

          const seen = new Set()
          const expectedNames = ['Home']
          for (const e of entries) {
            if (
              !e ||
              typeof e.name !== 'string' ||
              e.name === '' ||
              e.name === 'Home' ||
              seen.has(e.name)
            ) {
              continue
            }
            seen.add(e.name)
            expectedNames.push(e.name)
          }
          const names = store.tabs.map((t) => t.name)
          expect(names).toEqual(expectedNames)
          expect(new Set(names).size).toBe(names.length)
          expect(store.tabs[0].closable).toBe(false)
          expect(names).toContain(store.activeTab)
          expect(store.activeTab).toBe(expectedNames.includes(active) ? active : 'Home')
        }
      ),
      { numRuns: 80 }
    )
  })
})

// ---------------------------------------------------------------------------
// BUG-38 (#18, 47c3ccf): non-envelope bodies settle definedly, never TypeError
// ---------------------------------------------------------------------------
describe('BUG-38 (#18): response envelope totality', () => {
  it('∀ JSON-ish bodies: resolves only for 2xx/409 codes, else rejects Error (never TypeError)', async () => {
    const bodyArb = fc.oneof(
      fc.constant(null),
      fc.constant(undefined),
      fc.constant(''),
      fc.string({ maxLength: 20 }),
      fc.integer({ min: -100, max: 100000 }),
      fc.boolean(),
      fc.array(fc.jsonValue(), { maxLength: 5 }),
      fc.constant({}),
      fc.record({
        code: fc.integer({ min: 100, max: 599 }).filter((c) => c !== 401),
        msg: fc.string({ maxLength: 10 }),
      }),
      fc.record({ msg: fc.string({ maxLength: 10 }) })
    )
    await fc.assert(
      fc.asyncProperty(bodyArb, async (body) => {
        const adapter = (config) =>
          Promise.resolve({
            data: body,
            status: 200,
            statusText: 'OK',
            headers: {},
            config,
          })
        let error = null
        let result = null
        try {
          result = await request.get('/api/prop-total', { adapter })
        } catch (e) {
          error = e
        }
        const code =
          body && typeof body === 'object' && !Array.isArray(body) ? body.code : undefined
        const isSuccess = typeof code === 'number' && ((code >= 200 && code < 300) || code === 409)
        if (isSuccess) {
          expect(error).toBeNull()
          expect(result).not.toBeNull()
        } else {
          expect(error).toBeInstanceOf(Error)
          expect(error).not.toBeInstanceOf(TypeError)
        }
      }),
      { numRuns: 60 }
    )
  })
})
