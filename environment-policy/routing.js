const environmentProxy = 'Environment Proxy'
const chromeProcess = 'PROCESS-NAME,chrome.exe'
const aiDomains = [
  'openai.com', 'chatgpt.com', 'oaistatic.com', 'oaiusercontent.com', 'chat.com',
  'anthropic.com', 'claude.ai', 'claude.com', 'claudeusercontent.com',
  'gemini.google.com', 'aistudio.google.com', 'generativelanguage.googleapis.com',
  'deepmind.google', 'perplexity.ai', 'grok.com', 'copilot.microsoft.com',
]
const protocols = new Set([
  'ss', 'ssr', 'vmess', 'vless', 'trojan', 'hysteria', 'hysteria2', 'tuic',
  'wireguard', 'anytls', 'snell', 'http', 'socks5', 'ssh', 'masque',
])
const reserved = new Set([
  'DIRECT', 'GLOBAL', 'REJECT', 'REJECT-DROP', 'PASS', 'COMPATIBLE',
  environmentProxy.toUpperCase(),
])

function isDomain(target) {
  const labels = target.split('.')
  return target.length <= 253 && labels.length > 1 &&
    /[a-z]/.test(labels.at(-1)) &&
    labels.every((label) => /^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/.test(label))
}

function isSingleAddress(kind, target) {
  if (kind === 'IP-CIDR') {
    return /^(?:\d{1,3}\.){3}\d{1,3}\/32$/.test(target) &&
      target.slice(0, -3).split('.').every((octet) => Number(octet) < 256)
  }
  if (kind !== 'IP-CIDR6' || !/^[a-f0-9:]+\/128$/.test(target)) return false
  const ip = target.slice(0, -4)
  const parts = ip.split('::')
  if (parts.length > 2) return false
  const groups = parts.flatMap((part) => part ? part.split(':') : [])
  return groups.every((group) => /^[a-f0-9]{1,4}$/.test(group)) &&
    (parts.length === 2 ? groups.length < 8 : groups.length === 8)
}

function parseWhitelist(text) {
  const entries = new Set()
  const lines = text.split(/\r?\n/)
  for (let index = 0; index < lines.length; index++) {
    const line = lines[index].trim()
    if (!line || line.startsWith('#')) continue
    const fields = line.split(',').map((field) => field.trim())
    const [kind, target = ''] = fields
    const host = target.toLowerCase()
    if (fields.length === 2 && (kind === 'DOMAIN' || kind === 'DOMAIN-SUFFIX') && isDomain(host)) {
      entries.add(kind + ',' + host + ',DIRECT')
    } else if (fields.length === 2 && isSingleAddress(kind, host)) {
      entries.add(kind + ',' + host + ',DIRECT,no-resolve')
    } else {
      throw new Error('Invalid whitelist entry at line ' + (index + 1))
    }
  }
  return [...entries]
}

function safeProxy(node) {
  return node && typeof node.name === 'string' && node.name.trim() === node.name &&
    node.name.length > 0 && !/[,\r\n]/.test(node.name) &&
    !reserved.has(node.name.toUpperCase()) && protocols.has(node.type) &&
    typeof node.server === 'string' && node.server.trim().length > 0 &&
    Number.isInteger(node.port) && node.port >= 1 && node.port <= 65535 &&
    !Object.hasOwn(node, 'dialer-proxy')
}

function readGlobalWhitelist(entries) {
  if (!Array.isArray(entries) || entries.length > 500 ||
      entries.some(entry => typeof entry !== 'string' || /[\r\n]/.test(entry))) return ''
  const text = entries.join('\n')
  try {
    parseWhitelist(text)
    return text
  } catch {
    return ''
  }
}

function applyEnvironmentPolicy(config, mode, whitelist) {
  if (!['rule', 'global', 'direct'].includes(mode)) throw new Error('Unknown environment mode')
  const whitelistRules = parseWhitelist(whitelist)
  const nodes = new Map()
  for (const node of Array.isArray(config.proxies) ? config.proxies : []) {
    if (safeProxy(node) && !nodes.has(node.name)) nodes.set(node.name, node)
  }

  config.mode = 'rule'
  config['find-process-mode'] = mode === 'direct' ? 'always' : 'strict'
  for (const key of ['proxy-providers', 'rule-providers', 'listeners', 'sub-rules', 'tunnels', 'environment-mode', 'environment-whitelist']) {
    delete config[key]
  }
  for (const key of Object.keys(config)) {
    if (key.startsWith('environment-whitelist-')) delete config[key]
  }
  config.proxies = [...nodes.values()]
  config['proxy-groups'] = nodes.size
    ? [{name: environmentProxy, type: 'select', proxies: [...nodes.keys()]}]
    : []

  const rules = ['DOMAIN,environment-' + mode + '.invalid,REJECT']
  const target = nodes.size ? environmentProxy : 'REJECT'
  if (mode === 'direct') {
    // mihomo can skip an outbound that does not support the connection's protocol.
    if (nodes.size) rules.push(chromeProcess + ',' + target)
    rules.push(chromeProcess + ',REJECT', 'PROCESS-NAME-REGEX,.+,DIRECT')
  } else {
    if (mode === 'rule') {
      for (const domain of aiDomains) {
        if (nodes.size) rules.push('DOMAIN-SUFFIX,' + domain + ',' + target)
        rules.push('DOMAIN-SUFFIX,' + domain + ',REJECT')
      }
      rules.push(...whitelistRules)
    }
    if (nodes.size) rules.push('MATCH,' + target)
  }
  rules.push('MATCH,REJECT')
  config.rules = rules
  return config
}
