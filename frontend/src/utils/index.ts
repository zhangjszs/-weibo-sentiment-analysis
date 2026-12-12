/**
 * #140：前端 utils 桶文件（`@/utils`）的类型化迁移。运行时语义逐字不变。
 *
 * 本文件是 `src/utils/` 的桶入口——`@/utils` 即解析到它。
 */

/** 日期类格式化函数接受的输入：Date 对象 / 可解析的字符串 / 毫秒时间戳。 */
export type DateInput = Date | string | number

/** D-2（#74）：`formatNumber` 的紧凑口径选项——调用方显式 opt-in，默认亿/万/k 口径不变。 */
export interface FormatNumberOptions {
  compact?: 'wk'
}

export function formatNumber(
  num?: number | null,
  decimals = 2,
  options: FormatNumberOptions = {}
): string {
  if (num === null || num === undefined) return '-'
  // NaN/Infinity 不是可展示的数字：此前 NaN 落 toLocaleString 输出 "NaN"、
  // Infinity 输出 "Infinity亿"，与空值同口径回退占位符（#74/#86 后续属性测试）
  if (!Number.isFinite(num)) return '-'

  // D-2（#74）：compact 'wk' 复刻 platform.vue 旧本地口径（w/k 缩写），
  // 调用方显式 opt-in，默认 亿/万/k 口径不变。
  if (options.compact === 'wk') {
    if (num >= 10000) {
      return (num / 10000).toFixed(decimals) + 'w'
    }
    if (num >= 1000) {
      return (num / 1000).toFixed(decimals) + 'k'
    }
    return num.toString()
  }

  if (num >= 100000000) {
    return (num / 100000000).toFixed(decimals) + '亿'
  }
  if (num >= 10000) {
    return (num / 10000).toFixed(decimals) + '万'
  }
  if (num >= 1000) {
    return (num / 1000).toFixed(decimals) + 'k'
  }

  return num.toLocaleString()
}

// D-2（#74）：本地 locale 日期口径单源（以下三函数分别收敛
// AnalysisSummary / useTasks+TaskProgress / platform formatTime 的旧本地实现，
// 可见输出与收敛前逐字一致）。
export function formatDateTime(value?: DateInput | null): string {
  if (!value) return '-'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return '-'
  return date.toLocaleString()
}

/**
 * 注意：catch 分支返回**原始输入**（而非字符串）——这是迁移前的既有行为，
 * 本切片逐字保留。因此返回类型如实为 `string | DateInput`。
 */
export function formatLocalDate(value?: DateInput | null): string | DateInput {
  if (!value) return '-'
  try {
    const date = new Date(value)
    // 与 formatDateTime 同口径：非法日期不输出字面 "Invalid Date"（#74 后续）
    if (Number.isNaN(date.getTime())) return '-'
    return date.toLocaleDateString('zh-CN')
  } catch {
    return value
  }
}

export function formatLocalMonthDay(value?: DateInput | null): string {
  if (!value) return ''
  if (Number.isNaN(new Date(value).getTime())) return ''
  return new Date(value).toLocaleDateString('zh-CN', {
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  })
}

// D-2 后续（#86）：秒→ms/s 口径单源（收敛 useTasks/TaskProgress 旧本地实现）。
export function formatDuration(seconds?: number | string | null): string {
  if (seconds == null) return '-'
  const value = Number(seconds)
  // 负数不是合法时长：此前负数走 ms 分支，极端负数 ×1000 还会溢出成
  // "-Infinity ms"（#86 后续属性测试发现），与不可用值同口径回退 '-'。
  if (!Number.isFinite(value) || value < 0) return '-'
  if (value < 1) return `${Math.round(value * 1000)} ms`
  return `${value.toFixed(3)} s`
}

/**
 * 预警 / 报告时间格式化：空值返回**空串**。
 *
 * 与 formatDateTime 的差异是刻意的——formatDateTime 对空值返回 '-'，
 * 而预警列表与报告表格的单元格在无时间时需要留空。收敛前 useAlert.js、
 * AlertList.vue、report.vue 各有一份逐字相同的本地实现，现统一到此处。
 */
export function formatTime(timeStr?: string | null): string {
  if (!timeStr) return ''
  const date = new Date(timeStr)
  if (Number.isNaN(date.getTime())) return ''
  return date.toLocaleString()
}

/**
 * 爬虫日志行级别分类：ERROR/CRITICAL → error，WARNING → warn，
 * INFO → info，其余 → debug。
 *
 * 收敛前 useSpider.js、useTasks.js、TaskList.vue 各有一份逐字相同的实现。
 */
export function getLogLevel(line: string): string {
  if (line.includes('ERROR') || line.includes('CRITICAL')) return 'log-error'
  if (line.includes('WARNING')) return 'log-warn'
  if (line.includes('INFO')) return 'log-info'
  return 'log-debug'
}

export function downloadBlob(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = filename
  document.body.appendChild(link)
  link.click()
  document.body.removeChild(link)
  URL.revokeObjectURL(url)
}

export function isEmpty(value: unknown): boolean {
  if (value === null || value === undefined) {
    return true
  }
  if (typeof value === 'string') {
    return value.trim() === ''
  }
  if (Array.isArray(value)) {
    return value.length === 0
  }
  if (typeof value === 'object') {
    return Object.keys(value).length === 0
  }
  return false
}

export function downloadCsv(filename: string, headers: string[], rows: unknown[][]): void {
  const escapeCell = (value: unknown): string => {
    if (value === null || value === undefined) return ''
    const str = String(value)
    const escaped = str.replaceAll('"', '""')
    if (/[",\n\r]/.test(escaped)) return `"${escaped}"`
    return escaped
  }

  const lines: string[] = []
  lines.push(headers.map(escapeCell).join(','))
  for (const row of rows) {
    lines.push(row.map(escapeCell).join(','))
  }

  const bom = '\uFEFF'
  const blob = new Blob([bom + lines.join('\n')], { type: 'text/csv;charset=utf-8' })
  downloadBlob(blob, filename)
}
