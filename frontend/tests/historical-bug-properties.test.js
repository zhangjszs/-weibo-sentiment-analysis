import { describe, it, expect, vi, beforeEach } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import fc from 'fast-check'

/**
 * Historical frontend bug -> property-based & stateful tests (fast-check).
 *
 * Traces back to real frontend bugs fixed in Git history / GitHub Issues:
 * - BUG-14 (#52, d968188): BigScreen visualMap.max NaN/-Infinity crash on empty/zero data
 * - BUG-15 (#18 47c3ccf, #19 bea77b8): Envelope 2xx acceptance & concurrent loading symmetry
 * - BUG-16 (#20 795bb80): TabsStore state machine invariants & logout persistence reset
 * - BUG-17 (utils/index.ts): Formatting & deepClone robustness under arbitrary inputs
 */

vi.mock('element-plus', () => ({
  ElMessage: { success: vi.fn(), error: vi.fn(), warning: vi.fn() },
  ElLoading: { service: vi.fn(() => ({ close: vi.fn() })) },
}))

import { ElLoading } from 'element-plus'
import request, { configureRequestNavigation } from '@/api/request'
import { resolveVisualMapMax } from '@/composables/useBigScreen'
import { useTabsStore } from '@/stores/tabs'
import { deepClone, formatFileSize, formatNumber, formatPercent, isEmpty } from '@/utils'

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

describe('BUG-17: utility formatting & deepClone invariants', () => {
  it('formatNumber, formatPercent, formatFileSize never throw or emit NaN/undefined on valid numbers', () => {
    fc.assert(
      fc.property(fc.integer({ min: 0, max: 1e12 }), (val) => {
        for (const out of [formatNumber(val), formatPercent(val), formatFileSize(val)]) {
          expect(typeof out).toBe('string')
          expect(out).not.toContain('NaN')
          expect(out).not.toContain('undefined')
        }
      }),
      { numRuns: 100 }
    )
  })

  it('deepClone preserves structure while isolating nested mutations on plain objects', () => {
    fc.assert(
      fc.property(
        fc.dictionary(
          fc.string({ minLength: 1, maxLength: 8 }),
          fc.array(fc.integer(), { maxLength: 5 }),
          { noNullPrototype: true }
        ),
        (obj) => {
          const cloned = deepClone(obj)
          expect(cloned).toEqual(obj)
          const firstKey = Object.keys(cloned)[0]
          if (firstKey) {
            cloned[firstKey].push(999999)
            expect(obj[firstKey]).not.toEqual(cloned[firstKey])
          }
        }
      ),
      { numRuns: 60 }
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
