// Keep the workers parallel. Only the order of inputs to the native V8
// reducer is stabilized; its conversion, source maps and output are unchanged.
const compareText = (a, b) => (a < b ? -1 : a > b ? 1 : 0)
const transformOrder = ['web', 'ssr', 'browser']

export function stabilizeCoverageReporting(provider, getProject) {
  if (
    provider?.name !== 'v8' ||
    typeof provider.readCoverageFiles !== 'function' ||
    typeof provider.onAfterSuiteRun !== 'function'
  ) {
    throw new Error('Stable coverage reporting requires Vitest’s V8 coverage provider.')
  }

  const groups = new Map()
  provider.onAfterSuiteRun = ({ coverage, transformMode, projectName, testFiles }) => {
    if (!coverage) return
    if (!transformOrder.includes(transformMode)) {
      throw new Error('Unexpected Vitest coverage transform mode: ' + transformMode)
    }
    const project = projectName || ''
    const groupKey = JSON.stringify([project, transformMode])
    if (!groups.has(groupKey)) {
      groups.set(groupKey, { project, transformMode, reports: new Map() })
    }
    // As in Vitest’s file-backed reader, a repeated suite replaces its old payload.
    const key = JSON.stringify([...testFiles].sort(compareText))
    groups.get(groupKey).reports.set(key, coverage)
  }

  provider.readCoverageFiles = async ({ onFileRead, onFinished }) => {
    const ordered = [...groups.values()].sort(
      (a, b) =>
        compareText(a.project, b.project) ||
        transformOrder.indexOf(a.transformMode) - transformOrder.indexOf(b.transformMode)
    )
    for (const { project, transformMode, reports } of ordered) {
      for (const [, coverage] of [...reports.entries()].sort(([a], [b]) => compareText(a, b))) {
        onFileRead(coverage)
      }
      await onFinished(getProject(project), transformMode)
    }
    groups.clear()
  }
}
