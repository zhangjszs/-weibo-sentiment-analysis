import { afterEach, describe, expect, it, vi } from 'vitest'

/**
 * #124：补齐 utils/index.ts 中未被 format-utils.test.js 覆盖的公开函数。
 * 纯函数断言真实输入/输出；浏览器 API 用 stub/spy 模拟并断言用户可见副作用
 * （Blob 内容、链接 href/download、URL 撤销）。
 *
 * 注：仅无 src 引用方的历史工具函数（formatPercent / formatDate /
 * formatRelativeTime / formatFileSize / debounce / throttle / copyToClipboard /
 * generateId / deepClone / downloadFile / getEnumLabel）已从 utils/index.ts
 * 删除，其专属用例随之移除；仍在使用的格式化函数由 format-utils.test.js 锁定。
 */

import { downloadBlob, downloadCsv, isEmpty } from '../src/utils/index'

function stubObjectUrl() {
  const createObjectURL = vi.fn(() => 'blob:mock-url')
  const revokeObjectURL = vi.fn()
  vi.stubGlobal('URL', { createObjectURL, revokeObjectURL })
  return { createObjectURL, revokeObjectURL }
}

afterEach(() => {
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

describe('downloadBlob', () => {
  it('用 createObjectURL 生成链接并在点击后撤销', () => {
    const { createObjectURL, revokeObjectURL } = stubObjectUrl()
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function () {
      expect(this.href).toBe('blob:mock-url')
      expect(this.download).toBe('export.csv')
      expect(document.body.contains(this)).toBe(true)
    })
    const blob = new Blob(['data'], { type: 'text/plain' })

    downloadBlob(blob, 'export.csv')

    expect(createObjectURL).toHaveBeenCalledWith(blob)
    expect(revokeObjectURL).toHaveBeenCalledWith('blob:mock-url')
    expect(click).toHaveBeenCalledTimes(1)
    expect(document.querySelectorAll('a')).toHaveLength(0)
  })
})

describe('isEmpty', () => {
  const cases = [
    [null, true],
    [undefined, true],
    ['', true],
    ['   ', true],
    [[], true],
    [{}, true],
    [[1], false],
    [{ a: 1 }, false],
    [0, false],
    [false, false],
    ['x', false],
  ]

  for (const [value, expected] of cases) {
    it(`isEmpty(${JSON.stringify(value)}) → ${expected}`, () => {
      expect(isEmpty(value)).toBe(expected)
    })
  }
})

describe('downloadCsv', () => {
  it('生成带 BOM 的 CSV，转义引号/逗号/换行并清空 null/undefined', () => {
    const { createObjectURL, revokeObjectURL } = stubObjectUrl()
    const CapturedBlob = class {
      constructor(parts, options) {
        this.parts = parts
        this.type = options && options.type
      }
    }
    vi.stubGlobal('Blob', CapturedBlob)
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function () {
      expect(this.download).toBe('out.csv')
      expect(this.href).toBe('blob:mock-url')
    })

    downloadCsv(
      'out.csv',
      ['名称', '备注', '数值'],
      [
        ['foo', 'a,b', 'say "hi"'],
        [null, undefined, 'line1\nline2'],
      ]
    )

    expect(createObjectURL).toHaveBeenCalledTimes(1)
    expect(click).toHaveBeenCalledTimes(1)
    expect(revokeObjectURL).toHaveBeenCalledWith('blob:mock-url')

    const blob = createObjectURL.mock.calls[0][0]
    expect(blob).toBeInstanceOf(CapturedBlob)
    expect(blob.type).toBe('text/csv;charset=utf-8')
    expect(blob.parts).toEqual(['\uFEFF名称,备注,数值\nfoo,"a,b","say ""hi"""\n,,"line1\nline2"'])
  })
})
