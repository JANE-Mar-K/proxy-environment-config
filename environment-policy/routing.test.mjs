import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { test } from 'node:test'
import { createScript } from 'node:vm'

const read = (name) => readFileSync(new URL(name, import.meta.url), 'utf8')
const { applyEnvironmentPolicy: apply, parseWhitelist } = createScript(
  read('routing.js') + '\n({ applyEnvironmentPolicy, parseWhitelist })',
).runInNewContext()

test('whitelist rejects broad networks and injected targets', () => {
  assert.equal(parseWhitelist(read('whitelist.txt')).length, 15)
  for (const rule of ['DOMAIN-SUFFIX,cn', 'DOMAIN,example.com,DIRECT', 'IP-CIDR,0.0.0.0/0']) {
    assert.throws(() => parseWhitelist(rule), /Invalid whitelist entry at line 1/)
  }
  assert.equal(parseWhitelist('IP-CIDR6,fd00::1/128')[0], 'IP-CIDR6,fd00::1/128,DIRECT,no-resolve')
  assert.throws(() => parseWhitelist('IP-CIDR6,garbage::1/128'), /Invalid whitelist entry/)
})

test('the protected group cannot select a direct alias or invalid chain', () => {
  const source = {
    mode: 'direct',
    proxies: [
      { name: 'valid', type: 'trojan', server: 'node.test', port: 443 },
      { name: 'alias', type: 'direct' },
      { name: 'chain', type: 'trojan', server: 'node.test', port: 443, 'dialer-proxy': 'alias' },
    ],
    listeners: [{ name: 'untrusted', proxy: 'DIRECT' }],
    rules: ['MATCH,DIRECT'],
  }
  for (const mode of ['rule', 'global', 'direct']) {
    const result = apply(structuredClone(source), mode, 'DOMAIN,example.com')
    assert.equal(result.mode, 'rule')
    assert.equal(result['proxy-groups'][0].proxies.join(','), 'valid')
    assert.equal(result.listeners, undefined)
    assert.equal(result.rules.includes('MATCH,DIRECT'), false)
    assert.equal(result.rules.includes('DOMAIN,example.com,DIRECT'), mode === 'rule')
    assert.equal(result.rules.at(-1), 'MATCH,REJECT')
  }
})

test('missing proxy nodes block rather than exposing Chrome or general proxy traffic', () => {
  const direct = apply({}, 'direct', '')
  assert.equal(direct.rules[1], 'PROCESS-NAME,chrome.exe,REJECT')
  assert.equal(direct.rules.at(-1), 'MATCH,REJECT')
  const global = apply({}, 'global', 'DOMAIN,example.com')
  assert.equal(global.rules.slice(1).join(), 'MATCH,REJECT')
})
