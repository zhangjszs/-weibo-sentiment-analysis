import { createRequire } from 'node:module'
import { describe, expect, it } from 'vitest'
import { stabilizeCoverageReporting } from './coverage-report-order.mjs'

const requireFrontend = createRequire(import.meta.url)
const requireV8 = createRequire(requireFrontend.resolve('@vitest/coverage-v8'))
const { mergeProcessCovs } = requireV8('@bcoe/v8-coverage')

// One minimized function record per suite from the #143/#147 reproduction.
const shapes = {
  login: [
    [1887, 2493, 3],
    [1950, 1957, 0],
    [2044, 2119, 2],
    [2119, 2196, 1],
    [2197, 2210, 0],
    [2250, 2284, 1],
    [2285, 2336, 0],
    [2337, 2341, 1],
    [2366, 2372, 1],
    [2373, 2380, 0],
  ],
  router: [
    [1887, 2493, 3],
    [1950, 1957, 0],
    [2044, 2119, 1],
    [2119, 2196, 2],
    [2197, 2210, 0],
    [2250, 2284, 2],
    [2285, 2336, 0],
    [2337, 2341, 2],
    [2366, 2372, 2],
    [2373, 2380, 0],
  ],
  tabs: [
    [1887, 2493, 13],
    [1926, 1932, 12],
    [1933, 1948, 11],
    [1950, 1957, 3],
    [1957, 2044, 10],
    [2044, 2119, 1],
    [2119, 2189, 9],
    [2189, 2196, 8],
    [2197, 2210, 1],
    [2250, 2284, 5],
    [2285, 2336, 4],
    [2337, 2341, 5],
    [2366, 2372, 8],
    [2373, 2380, 1],
  ],
}

const orders = [
  ['login', 'router', 'tabs'],
  ['login', 'tabs', 'router'],
  ['router', 'login', 'tabs'],
  ['router', 'tabs', 'login'],
  ['tabs', 'login', 'router'],
  ['tabs', 'router', 'login'],
]
const fakeProvider = () => ({
  name: 'v8',
  readCoverageFiles: () => {},
  onAfterSuiteRun: () => {},
})
const payload = (suite) => ({
  result: [
    {
      scriptId: '0',
      url: 'file:///fixture/tabs.ts',
      startOffset: 209,
      functions: [
        {
          functionName: 'addTab',
          isBlockCoverage: true,
          ranges: shapes[suite].map(([startOffset, endOffset, count]) => ({
            startOffset,
            endOffset,
            count,
          })),
        },
      ],
    },
  ],
})

describe('deterministic V8 reporting order', () => {
  it('produces the same raw native merged ranges across all six delivery orders', async () => {
    const legacy = orders.map((order) =>
      order.reduce((merged, suite) => mergeProcessCovs([merged, payload(suite)]), { result: [] })
    )
    expect(new Set(legacy.map((entry) => JSON.stringify(entry))).size).toBeGreaterThan(1)

    const stable = []
    for (const order of orders) {
      const provider = fakeProvider()
      stabilizeCoverageReporting(provider, (project) => project)
      for (const suite of order) {
        provider.onAfterSuiteRun({
          coverage: payload(suite),
          transformMode: 'web',
          testFiles: [`tests/${suite}.test.js`],
        })
      }
      let merged = { result: [] }
      let delivered = 0
      await provider.readCoverageFiles({
        onFileRead(coverage) {
          delivered++
          merged = mergeProcessCovs([merged, coverage])
        },
        async onFinished() {},
      })
      expect(delivered).toBe(3)
      stable.push(merged)
    }
    expect(new Set(stable.map((entry) => JSON.stringify(entry))).size).toBe(1)
    // Canonical order changes no input; it reproduces that order's native result.
    expect(stable[0]).toEqual(legacy[0])
  })

  it('keeps each project and transform separate and replaces only repeat reports', async () => {
    const provider = fakeProvider()
    stabilizeCoverageReporting(provider, (project) => 'project:' + project)
    const collect = (projectName, transformMode, suite, label) =>
      provider.onAfterSuiteRun({
        coverage: { label, result: [] },
        projectName,
        transformMode,
        testFiles: [suite],
      })
    collect('b', 'web', 'a', 'b-web')
    collect('a', 'ssr', 'a', 'a-ssr')
    collect('a', 'web', 'b', 'superseded')
    collect('a', 'web', 'a', 'a-web-first')
    collect('a', 'web', 'b', 'a-web-second')
    const sequence = []
    await provider.readCoverageFiles({
      onFileRead: (coverage) => sequence.push(coverage.label),
      onFinished: async (project, transform) => sequence.push(project + ':' + transform),
    })
    expect(sequence).toEqual([
      'a-web-first',
      'a-web-second',
      'project:a:web',
      'a-ssr',
      'project:a:ssr',
      'b-web',
      'project:b:web',
    ])
  })
})
