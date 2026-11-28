import { mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { createScript } from 'node:vm'
import { dump, load } from 'js-yaml'
import { createStockBundle } from './stock.mjs'

const [output, runtime, legacy, selection] = process.argv.slice(2)
if (!output || !runtime || !legacy || !selection) process.exit(2)

try {
  const whitelist = readFileSync(new URL('./whitelist.txt', import.meta.url), 'utf8')
  const previous = readFileSync(legacy, 'utf8')
  const preferred = JSON.parse(readFileSync(selection, 'utf8'))
  const bundle = createStockBundle(whitelist, previous, undefined, preferred)
  const compile = createScript(bundle.script + '\nmain').runInNewContext()
  const settings = load(readFileSync(runtime, 'utf8'))
  settings[bundle.policy.whitelistField] = bundle.policy.allow.map(entry => entry.join(','))
  const candidate = compile(settings, 'local-preflight')
  if (!candidate.proxies.length) throw new Error('No eligible subscribed nodes')
  if (preferred && candidate['proxy-groups'][0].proxies[0] !== preferred) {
    throw new Error('The current node cannot be retained in the candidate')
  }
  mkdirSync(output)
  writeFileSync(join(output, 'Script.js'), bundle.script, { mode: 0o600 })
  writeFileSync(join(output, 'policy.json'), JSON.stringify(bundle.policy, null, 2), { mode: 0o600 })
  writeFileSync(join(output, 'candidate.yaml'), dump(JSON.parse(JSON.stringify(candidate))), { mode: 0o600 })
  process.stdout.write('Candidate generated with ' + candidate.proxies.length + ' eligible nodes\n')
} catch (error) {
  if (error.mark) process.stderr.write('Invalid input at line ' + (error.mark.line + 1) + '\n')
  else process.stderr.write(error.message + '\n')
  process.exitCode = 1
}
