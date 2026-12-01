"""Run DNS and WebRTC probes in a temporary Chrome profile under the user's policies."""
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
from secrets import token_urlsafe
import subprocess
from tempfile import TemporaryDirectory
from time import monotonic


CHROME = Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe")

def chrome_path():
    local = Path(os.environ["LOCALAPPDATA"]) / "Google/Chrome/Application/chrome.exe"
    x86 = Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Google/Chrome/Application/chrome.exe"
    return next((path for path in (CHROME, local, x86) if path.is_file()), CHROME)


PAGE = b"""<!doctype html><meta charset="utf-8"><link rel="icon" href="data:,">
<script>
async function dns() {
    const url = 'https://edns.ip-api.com/json?probe=' + crypto.randomUUID();
    const reply = await fetch(url, {cache: 'no-store', signal: AbortSignal.timeout(10500)});
    if (!reply.ok) throw new Error('DNS probe failed');
    return (await reply.json()).dns;
}

async function webrtc() {
    const pc = new RTCPeerConnection({iceServers: [
        {urls: 'stun:stun.l.google.com:19302'},
        {urls: 'stun:stun.cloudflare.com:3478'}
    ]});
    const candidates = [], errors = [];
    let complete = false;
    try {
        pc.createDataChannel('test');
        await new Promise((resolve) => {
            const timer = setTimeout(resolve, 9500);
            pc.onicecandidate = ({candidate}) => {
                if (!candidate) {
                    complete = true;
                    clearTimeout(timer);
                    resolve();
                } else if (candidate.protocol === 'udp' && candidates.length < 32) {
                    candidates.push({address: candidate.address, type: candidate.type,
                                     related: candidate.relatedAddress});
                }
            };
            pc.onicecandidateerror = (event) => {
                if (errors.length < 8) errors.push(event.errorCode);
            };
            pc.createOffer().then(offer => pc.setLocalDescription(offer)).catch(() => {
                clearTimeout(timer);
                resolve();
            });
        });
        return {candidates, complete, errors};
    } finally {
        pc.close();
    }
}

Promise.allSettled([dns(), dns(), dns(), webrtc()]).then(([a, b, c, w]) => {
    fetch(location.pathname, {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({dns: [a.value, b.value, c.value].filter(Boolean),
                              webrtc: w.value || null}),
    });
});
</script>"""


def collect():
    chrome = chrome_path()
    if not chrome.is_file():
        raise ValueError("在已配置的路径找不到 Chrome。")

    route = "/" + token_urlsafe(20)
    result = []

    class Handler(BaseHTTPRequestHandler):
        def setup(self):
            super().setup()
            self.connection.settimeout(1)

        def log_message(self, *_args):
            pass

        def do_GET(self):
            if self.path != route:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(PAGE)))
            self.end_headers()
            self.wfile.write(PAGE)

        def do_POST(self):
            length = self.headers.get("Content-Length", "")
            if self.path != route or not length.isdigit() or not 0 < int(length) <= 16384:
                self.send_error(400)
                return
            try:
                data = json.loads(self.rfile.read(int(length)))
            except (ValueError, OSError):
                self.send_error(400)
                return
            if not isinstance(data, dict):
                self.send_error(400)
                return
            result.append(data)
            self.send_response(204)
            self.end_headers()

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        server.timeout = 0.3
        url = f"http://127.0.0.1:{server.server_port}{route}"
        with TemporaryDirectory(prefix="chrome-network-probe-", ignore_cleanup_errors=True) as profile:
            browser = subprocess.Popen(
                [str(chrome), "--headless=new", f"--user-data-dir={profile}", "--no-first-run",
                 "--no-default-browser-check", "--disable-background-networking",
                 "--disable-component-update", "--disable-sync", "--disable-extensions", url],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
            try:
                deadline = monotonic() + 18
                while not result and browser.poll() is None and monotonic() < deadline:
                    server.handle_request()
            finally:
                if browser.poll() is None:
                    browser.terminate()
                    browser.wait(timeout=5)
    if not result:
        raise ValueError("临时 Chrome 未返回检测结果。")
    return result[0]
