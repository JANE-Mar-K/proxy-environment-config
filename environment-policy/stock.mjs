import { createHash, randomBytes } from 'node:crypto'
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { join, resolve } from 'node:path'
import { pathToFileURL } from 'node:url'
import { createScript } from 'node:vm'

const policySource = readFileSync(new URL('./routing.js', import.meta.url), 'utf8')
const { parseWhitelist, aiDomains } = createScript(
  policySource + '\n({parseWhitelist, aiDomains})',
).runInNewContext()

export function createStockBundle(whitelist, legacy = '', ports = [17897, 17898, 17899], preferred = '', options = {}) {
  if (ports.length !== 3 || new Set(ports).size !== 3 ||
      ports.some((port) => !Number.isInteger(port) || port < 1024 || port > 65535)) {
    throw new Error('Choose three distinct unprivileged loopback ports')
  }
  const allow = parseWhitelist(whitelist).map((rule) => rule.split(',').slice(0, 2))
  const [relay, protectedPort, directPort] = ports
  const credentials = options.identity?.credentials ??
    { username: 'environment-chrome', password: randomBytes(24).toString('hex') }
  const marker = options.identity?.marker ?? 'environment-stock-' + createHash('sha256')
    .update(JSON.stringify({ whitelist, ports, credentials })).digest('hex').slice(0, 20) + '.invalid'
  const policy = { marker, relay, protected: protectedPort, direct: directPort, credentials, allow, ai: [...aiDomains] }
  policy.whitelistScope = 'global'
  policy.whitelistField = 'environment-whitelist-' + marker
  const script = policySource + `
function runLegacyPolicy(config, profileName) {
  const oldMain = (function () {
${legacy}
    return typeof main === 'function' ? main : null;
  })();
  return oldMain ? oldMain(config, profileName) : config;
}
function main(config, profileName) {
  const selected = config.mode;
  const whitelist = readGlobalWhitelist(config[${JSON.stringify(policy.whitelistField)}]);
  const input = runLegacyPolicy(config, profileName);
  const output = applyEnvironmentPolicy(input, 'rule', whitelist);
  const target = output.proxies.length ? environmentProxy : 'REJECT';
  const candidates = output['proxy-groups'][0]?.proxies;
  if (candidates?.includes(${JSON.stringify(preferred)})) {
    candidates.splice(candidates.indexOf(${JSON.stringify(preferred)}), 1);
    candidates.unshift(${JSON.stringify(preferred)});
  }
  output.rules[0] = ${JSON.stringify('DOMAIN,' + marker + ',REJECT')};
  output.mode = ['rule', 'global', 'direct'].includes(selected) ? selected : 'rule';
  output['proxy-groups'].push({ name: 'GLOBAL', type: 'select', proxies: [target] });
  output.listeners = [
    { name: 'environment-chrome-protected', type: 'http', listen: '127.0.0.1',
      port: ${protectedPort}, proxy: target, users: [${JSON.stringify(credentials)}] },
    { name: 'environment-chrome-whitelist', type: 'http', listen: '127.0.0.1',
      port: ${directPort}, proxy: 'DIRECT', users: [${JSON.stringify(credentials)}] },
  ];
  return output;
}
`
  return { script, policy }
}

if (process.argv[1] && pathToFileURL(resolve(process.argv[1])).href === import.meta.url) {
  const [output, whitelist, legacy] = process.argv.slice(2)
  try {
    if (!output) throw new Error('Usage: node stock.mjs <new-output-directory> [whitelist.txt] [legacy-script.js]')
    const bundle = createStockBundle(
      readFileSync(whitelist || new URL('./whitelist.txt', import.meta.url), 'utf8'),
      legacy ? readFileSync(legacy, 'utf8') : '',
    )
    mkdirSync(output)
    writeFileSync(join(output, 'Script.js'), bundle.script, { mode: 0o600 })
    writeFileSync(join(output, 'policy.json'), JSON.stringify(bundle.policy, null, 2), { mode: 0o600 })
    writeFileSync(join(output, 'Merge.yaml'),
      bundle.policy.whitelistField + ': ' + JSON.stringify(bundle.policy.allow.map(entry => entry.join(','))) + '\n')
  } catch (error) {
    process.stderr.write(error.message + '\n')
    process.exitCode = 1
  }
}
