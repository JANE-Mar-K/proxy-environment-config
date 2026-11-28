"""Exercise the native Verge modes without touching the user's controller or Chrome profile."""
import argparse
from contextlib import ExitStack, closing
import http.client
from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path
import shutil
import socket
import subprocess
from tempfile import TemporaryDirectory
from threading import Thread


HERE = Path(__file__).resolve().parent


def load(name):
    spec = spec_from_file_location(name, HERE / (name + ".py"))
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


mock = load("runtime-test")
bridge_module = load("chrome-bridge")


def verify_recovery():
    with TemporaryDirectory(prefix="verge-recovery-") as folder:
        root = Path(folder)
        profiles = root / "profiles"
        profiles.mkdir()
        marker = "environment-stock-" + "a" * 20 + ".invalid"
        program = f"// {marker}\n"
        (root / "Script.js").write_text(program, encoding="utf-8")
        profile = profiles / "Script.js"
        assert bridge_module.recover_managed_extension(root, root, marker)
        assert profile.read_text(encoding="utf-8") == program
        assert not bridge_module.recover_managed_extension(root, root, marker)
        profile.write_text("// default\nfunction main(config) { return config; }\n", encoding="utf-8")
        assert bridge_module.recover_managed_extension(root, root, marker)
        profile.write_text("function main(config) { config.mode = 'direct'; return config; }", encoding="utf-8")
        assert not bridge_module.recover_managed_extension(root, root, marker)


def generate(root, origin, proxy, ports):
    node_source = """
import { writeFileSync } from 'node:fs'
import { createScript } from 'node:vm'
import { dump } from 'js-yaml'
import { createStockBundle } from './environment-policy/stock.mjs'
const [root, origin, proxy, port, api, ...ports] = process.argv.slice(1)
const { script, policy } = createStockBundle('DOMAIN,white.test\\nDOMAIN,chatgpt.com\\nIP-CIDR,127.0.0.1/32',
  'function main(config) { config.log_level_legacy_test = true; return config; }',
  ports.map(Number))
const main = createScript(script + '\\nmain').runInNewContext()
const config = main({
  mode: 'rule',
  'mixed-port': Number(port),
  'allow-lan': false,
  'bind-address': '127.0.0.1',
  'external-controller': '127.0.0.1:' + api,
  [policy.whitelistField]: ['DOMAIN,white.test', 'DOMAIN,chatgpt.com', 'IP-CIDR,127.0.0.1/32'],
  'environment-whitelist': ['DOMAIN,untrusted.test'],
  rules: ['DOMAIN,untrusted.test,DIRECT', 'IP-CIDR,10.0.0.0/8,DIRECT'],
  hosts: { 'white.test': '127.0.0.1', 'chatgpt.com': '127.0.0.1' },
  proxies: [{ name: 'test-remote', type: 'http', server: '127.0.0.1', port: Number(proxy) }],
}, 'isolated')
if (!config.log_level_legacy_test) throw new Error('Legacy extension was not run')
delete config.log_level_legacy_test
const roundTrip = JSON.parse(JSON.stringify(config))
if (roundTrip.rules.some(rule => rule.endsWith(',DIRECT') && rule.includes('untrusted.test')) ||
    roundTrip.rules.some(rule => rule.includes('10.0.0.0/8'))) throw new Error('Inherited or invalid direct rule')
writeFileSync(root + '/config.yaml', dump(roundTrip))
roundTrip.rules = roundTrip.rules.filter(rule => rule !== 'DOMAIN,white.test,DIRECT')
writeFileSync(root + '/revised.yaml', dump(roundTrip))
writeFileSync(root + '/policy.json', JSON.stringify(policy))
"""
    subprocess.run(
        ["node", "--input-type=module", "-e", node_source, str(root), str(origin), str(proxy), *map(str, ports)],
        cwd=HERE.parent, check=True,
    )
    return json.loads((root / "policy.json").read_text(encoding="utf-8"))


def update_mode(port, mode):
    with closing(http.client.HTTPConnection("127.0.0.1", port, timeout=3)) as conn:
        conn.request("PATCH", "/configs", json.dumps({"mode": mode}), {"Content-Type": "application/json"})
        status = conn.getresponse().status
        assert status == 204, status


def verify(core, chrome):
    curl = shutil.which("curl.exe")
    assert curl
    with mock.server() as origin, mock.server() as proxy, TemporaryDirectory(prefix="verge-stock-") as folder:
        root = Path(folder)
        with ExitStack() as stack:
            sockets = [stack.enter_context(socket.socket()) for _ in range(5)]
            for sock in sockets:
                sock.bind(("127.0.0.1", 0))
            ports = [sock.getsockname()[1] for sock in sockets]
        mixed, api, relay, _, direct = ports
        policy = generate(root, origin.server_port, proxy.server_port, ports)
        config = root / "config.yaml"
        args = [str(core), "-d", str(root), "-f", str(config)]
        subprocess.run([*args, "-t"], check=True, capture_output=True)
        controller = bridge_module.Controller(config)
        with bridge_module.Bridge(policy, controller) as server, (root / "core.log").open("wb") as log:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            process = subprocess.Popen(args, stdout=log, stderr=subprocess.STDOUT)
            try:
                mock.wait_for_config(api)
                assert controller.ready(policy["marker"])
                assert mock.request(curl, direct, "127.0.0.1", origin.server_port) == "BLOCKED"
                global_proxy = controller.get("/proxies/GLOBAL")["all"]
                assert global_proxy == ["Environment Proxy"], global_proxy
                for mode, expected in {
                    "rule": ("DIRECT", "DIRECT", "PROXY"),
                    "global": ("PROXY", "PROXY", "PROXY"),
                    "direct": ("DIRECT", "PROXY", "PROXY"),
                }.items():
                    update_mode(api, mode)
                    actual = (
                        mock.request(curl, mixed, "white.test", origin.server_port),
                        mock.request(curl, relay, "white.test", origin.server_port),
                        mock.request(curl, relay, "chatgpt.com", origin.server_port),
                    )
                    assert actual == expected, (mode, actual, expected)
                    if chrome:
                        rendered = mock.request_chrome(chrome, relay, origin, root / f"chrome-{mode}")
                        assert rendered == expected[1], (mode, rendered, expected[1])
                    print(f"{mode}: {actual}", flush=True)
                controller.request("/configs?force=true", "PUT", json.dumps({
                    "payload": (root / "revised.yaml").read_text(encoding="utf-8"),
                }))
                assert controller.mode() == "rule"
                assert mock.request(curl, relay, "white.test", origin.server_port) == "PROXY"
                assert mock.request(curl, relay, "127.0.0.1", origin.server_port) == "DIRECT"
                print("live whitelist removal: the bridge used the updated core rules", flush=True)
                process.terminate()
                process.wait(timeout=5)
                assert mock.request(curl, relay, "white.test", origin.server_port) == "BLOCKED"
                if chrome:
                    assert mock.request_chrome(chrome, relay, origin, root / "chrome-offline") == "BLOCKED"
                print("core stopped: blocked without origin traffic", flush=True)
            finally:
                if process.poll() is None:
                    process.terminate()
                    process.wait(timeout=5)
                server.shutdown()
                thread.join(timeout=5)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("core", type=Path)
    parser.add_argument("--chrome", type=Path)
    parsed = parser.parse_args()
    verify_recovery()
    verify(parsed.core.resolve(), parsed.chrome)
