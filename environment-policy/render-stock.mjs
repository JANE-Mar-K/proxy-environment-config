import { readFileSync, writeFileSync } from 'node:fs'
import { createScript } from 'node:vm'
import { dump, load } from 'js-yaml'

const [script, profile, result, mode, policyPath] = process.argv.slice(2)
if (!result || !['rule', 'global', 'direct'].includes(mode)) process.exit(2)
try {
  const main = createScript(readFileSync(script, 'utf8') + '\nmain').runInNewContext()
  const current = load(readFileSync(profile, 'utf8'))
  current.mode = mode
  if (policyPath) {
    const policy = JSON.parse(readFileSync(policyPath, 'utf8'))
    current[policy.whitelistField] = policy.allow.map(entry => entry.join(','))
  }
  const next = main(current, 'local-activation')
  if (!next['proxy-groups']?.length || !next.rules?.[0]?.startsWith('DOMAIN,environment-stock-')) {
    throw new Error('Expected stock routing policy is absent')
  }
  writeFileSync(result, dump(JSON.parse(JSON.stringify(next))), { mode: 0o600 })
} catch {
  process.stderr.write('Cannot render the staged environment policy\n')
  process.exitCode = 1
}
