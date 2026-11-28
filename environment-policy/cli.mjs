import { readFileSync } from 'node:fs'
import { createScript } from 'node:vm'
import { dump, load } from 'js-yaml'

const [mode, profile, whitelist, ...extra] = process.argv.slice(2)
try {
  if (!profile || extra.length) {
    throw new Error('Usage: <rule|global|direct> <profile.yaml> [whitelist.txt]')
  }
  const script = readFileSync(new URL('./routing.js', import.meta.url), 'utf8')
  const apply = createScript(script + '\napplyEnvironmentPolicy').runInNewContext()
  let config
  try {
    config = load(readFileSync(profile, 'utf8'))
  } catch (error) {
    throw new Error(error.mark ? 'Invalid profile at line ' + (error.mark.line + 1) : 'Could not read profile')
  }
  if (!config || typeof config !== 'object' || Array.isArray(config)) {
    throw new Error('The profile must be a YAML mapping')
  }
  const allow = whitelist || new URL('./whitelist.txt', import.meta.url)
  const result = apply(config, mode, readFileSync(allow, 'utf8'))
  if (result.proxies.length === 0) {
    process.stderr.write('No eligible proxy nodes. Traffic requiring a proxy is blocked.\n')
  }
  process.stdout.write(dump(JSON.parse(JSON.stringify(result)), { noRefs: true }))
} catch (error) {
  process.stderr.write(error.message + '\n')
  process.exitCode = 1
}
