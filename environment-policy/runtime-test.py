import argparse
from contextlib import closing, contextmanager
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
import shutil
import socket
import subprocess
from tempfile import TemporaryDirectory
from threading import Thread
import time


class MockHTTP(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_GET(self):
        self.server.requests += 1
        body = b"DIRECT"
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_CONNECT(self):
        self.send_response(200, "Connection Established")
        self.end_headers()
        while self.rfile.readline(8192) not in (b"\r\n", b"\n", b""):
            pass
        self.wfile.write(b"HTTP/1.1 200 OK\r\nContent-Length: 5\r\nConnection: close\r\n\r\nPROXY")


@contextmanager
def server():
    with ThreadingHTTPServer(("127.0.0.1", 0), MockHTTP) as instance:
        instance.requests = 0
        thread = Thread(target=instance.serve_forever, daemon=True)
        thread.start()
        try:
            yield instance
        finally:
            instance.shutdown()
            thread.join()


def request(curl, mixed, host, origin):
    result = subprocess.run(
        [str(curl), "--silent", "--show-error", "--fail", "--max-time", "3", "--noproxy", "",
         "--proxy", f"http://127.0.0.1:{mixed}", f"http://{host}:{origin}/"],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=8,
    )
    return result.stdout if result.returncode == 0 else "BLOCKED"


def request_chrome(chrome, mixed, origin, profile):
    origin_requests = origin.requests
    result = subprocess.run(
        [str(chrome), "--headless=new", f"--user-data-dir={profile}", "--no-first-run",
         "--no-default-browser-check", "--disable-background-networking", "--disable-component-update",
         "--disable-extensions", "--disable-sync", "--disable-breakpad", "--disable-gpu",
         f"--proxy-server=http://127.0.0.1:{mixed}", "--proxy-bypass-list=<-loopback>",
         "--dump-dom", f"http://127.0.0.1:{origin.server_port}/"],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=25,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    if origin.requests != origin_requests:
        return "DIRECT"
    match = re.search(r'<pre[^>]*>(DIRECT|PROXY)</pre>', result.stdout)
    if match:
        return match.group(1)
    failures = re.findall(r"(?:net::)?ERR_[A-Z_]+", result.stderr + result.stdout)
    if any(code.split("::")[-1] in {
        "ERR_HTTP_RESPONSE_CODE_FAILURE", "ERR_PROXY_CONNECTION_FAILED",
        "ERR_CONNECTION_REFUSED", "ERR_TUNNEL_CONNECTION_FAILED", "ERR_EMPTY_RESPONSE",
    } for code in failures):
        return "BLOCKED"
    if result.returncode == 0 and result.stdout.strip():
        return "BLOCKED"
    raise AssertionError(("Unknown Chrome result", result.returncode, failures, result.stderr.splitlines()[-3:]))


def wait_for_config(api):
    for _ in range(45):
        with closing(http.client.HTTPConnection("127.0.0.1", api, timeout=0.25)) as conn:
            try:
                conn.request("GET", "/configs")
                response = conn.getresponse()
                if response.status == 200:
                    return json.loads(response.read())
            except OSError:
                time.sleep(0.1)
    raise AssertionError("The isolated controller did not become ready")


def verify(core, curl, chrome_name, mode, origin, upstream, root, *, dead=False, chrome=None):
    with socket.socket() as mixed_socket, socket.socket() as api_socket:
        mixed_socket.bind(("127.0.0.1", 0))
        api_socket.bind(("127.0.0.1", 0))
        mixed, api = mixed_socket.getsockname()[1], api_socket.getsockname()[1]
    source = root / "source.yaml"
    source.write_text(
        f"mixed-port: {mixed}\nbind-address: 127.0.0.1\nallow-lan: false\n"
        f"external-controller: 127.0.0.1:{api}\n"
        f"hosts: {{white.test: 127.0.0.1, chatgpt.com: 127.0.0.1}}\n"
        f"proxies:\n- {{name: mock, type: http, server: 127.0.0.1, port: {upstream}}}\n"
        "- {name: alias, type: direct}\n"
        "proxy-groups: [{name: untrusted, type: select, proxies: [DIRECT]}]\n"
        "rules: ['MATCH,DIRECT']\n",
        encoding="utf8",
    )
    whitelist = root / "whitelist.txt"
    whitelist.write_text("DOMAIN,white.test\nDOMAIN,chatgpt.com\n", encoding="utf8")
    config = root / "config.yaml"
    cli = Path(__file__).with_name("cli.mjs")
    with config.open("wb") as output:
        subprocess.run(["node", str(cli), mode, str(source), str(whitelist)], stdout=output, check=True)
    args = [str(core), "-d", str(root), "-f", str(config)]
    subprocess.run([*args, "-t"], stdout=subprocess.DEVNULL, check=True)
    with (root / "test.log").open("wb") as log:
        app = subprocess.Popen(args, stdout=log, stderr=subprocess.STDOUT)
        try:
            snapshot = wait_for_config(api)
            assert snapshot["mode"] == "rule", snapshot["mode"]
            ordinary = request(curl, mixed, "127.0.0.1", origin.server_port)
            allowed = request(curl, mixed, "white.test", origin.server_port)
            ai = request(curl, mixed, "chatgpt.com", origin.server_port)
            chrome_request = request(chrome_name, mixed, "127.0.0.1", origin.server_port)
            actual = (ordinary, allowed, ai, chrome_request)
            expected = {
                "global": ("PROXY", "PROXY", "PROXY", "PROXY"),
                "rule": ("PROXY", "DIRECT", "PROXY", "PROXY"),
                "direct": ("DIRECT", "DIRECT", "DIRECT", "BLOCKED" if dead else "PROXY"),
            }[mode]
            assert actual == expected, (mode, dead, actual, expected)
            print(f"{mode}{' dead node' if dead else ''}: {actual}")
            if chrome and mode == "direct":
                chrome_result = request_chrome(chrome, mixed, origin, root / f"chrome-{dead}")
                assert chrome_result == expected[-1], (chrome_result, expected[-1])
                print(f"Chrome headless{' dead node' if dead else ''}: {chrome_result}")
        finally:
            app.terminate()
            app.wait(timeout=5)


def main():
    parser = argparse.ArgumentParser(description="Verify the Windows core using loopback test traffic only.")
    parser.add_argument("core", type=Path)
    parser.add_argument("--chrome", type=Path)
    args = parser.parse_args()
    curl = shutil.which("curl.exe")
    if not curl:
        parser.error("Windows curl.exe is required")
    with server() as origin, server() as upstream, TemporaryDirectory(prefix="verge-policy-test-") as folder:
        root = Path(folder)
        chrome_name = root / "chrome.exe"
        # A second name lets the test exercise Windows process discovery without a browser session.
        shutil.copyfile(curl, chrome_name)
        for mode in ("rule", "global", "direct"):
            verify(args.core.resolve(), curl, chrome_name, mode, origin, upstream.server_port, root, chrome=args.chrome)
        with socket.socket() as dead_proxy:
            dead_proxy.bind(("127.0.0.1", 0))
            verify(args.core.resolve(), curl, chrome_name, "direct", origin, dead_proxy.getsockname()[1], root,
                   dead=True, chrome=args.chrome)


if __name__ == "__main__":
    main()
