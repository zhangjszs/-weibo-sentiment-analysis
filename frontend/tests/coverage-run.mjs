import { createVitest, parseCLI } from 'vitest/node'
import { stabilizeCoverageReporting } from './coverage-report-order.mjs'

const { filter, options } = parseCLI(['vitest', 'run', '--coverage', ...process.argv.slice(2)])
const ctx = await createVitest('test', options)
try {
  await ctx.initCoverageProvider()
  stabilizeCoverageReporting(ctx.coverageProvider, (project) => ctx.getProjectByName(project))
  await ctx.start(filter)
} finally {
  await ctx.close()
}
