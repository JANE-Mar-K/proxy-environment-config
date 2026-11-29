# Environment policy

The stock Windows setup keeps the native Verge mode controls and uses the same policy compiler as the Linux Docker package. Input subscriptions and loopback credentials are local to the installation. The image carries the compiler and Windows companion sources.

## Docker

```sh
docker load -i clash-verge-environment-0.4.2-docker.tar
docker run --rm --network none -v "/absolute/profile/folder:/input:ro" clash-verge-environment:0.4.2 rule /input/profile.yaml > profile-policy.yaml
```

Use `global` or `direct` to render another mode. An optional third argument points to a custom whitelist, for example `/input/whitelist.txt`. The rendered profile contains credentials if the input contains them. Store the output with the same access restrictions as the original file.

The image is an offline compiler for linux/amd64. Windows process discovery, system routing and browser protection run on the Windows host. The supplied route test uses an isolated mihomo core and only loopback endpoints.

```sh
node --test environment-policy/routing.test.mjs
python environment-policy/runtime-test.py path/to/verge-mihomo.exe
docker build -t clash-verge-environment:0.4.2 environment-policy
```

## Stock Windows setup

The stock setup uses Clash Verge Rev 2.5.10 and Python 3.11 or later. Import and activate the subscription in Verge first. A fresh routing setup uses `host-setup.py prepare`, followed by `host-setup.py apply` with the managed application paths configured. Chrome's normal profile uses the local managed proxy settings from `chrome-policy.py`. The setup and repair tools keep runtime data under the current user's application-data directories.

Use `install-desktop.py` to install the monitor and desktop controls without replacing existing model settings or observation files. Set up a Python virtual environment under the chosen agent directory before registering `verge-hud.bat`. Per-machine profiles, controller credentials, provider keys and observation history belong in the runtime folders.

The local bridge listens on 17897. Native Global mode exposes only the validated proxy group. Chrome uses the same proxy in Direct mode, and gets explicitly whitelisted destinations in Rule mode. When the expected live rules or local bridge are unavailable, Chrome navigation configured to use the bridge fails. The existing native TUN remains a separate coverage boundary for other processes.

Set the Windows login shortcut to a supported base `pythonw.exe` with arguments `-B "%LOCALAPPDATA%\ClashEnvironment\startup_recovery.py" "<path to clash-verge.exe>"`. The helper starts the relay and checks the core. It retries Verge once when TUN and auto-launch are enabled, the service is running, no core process exists, and the stock startup log records the runtime-configuration failure for the current process. Diagnostics go to `startup-recovery.log` in the same directory. Run with `--verify-only` to perform the readiness check.

The protected Chrome shortcut uses a separate browser profile. Default Chrome requires permission to write its managed settings.

Set Verge's native Startup Script to `verge-hud.bat` in the Network Agent folder. The desktop shortcut can also launch the HUD. The HUD calls local Python functions for status, the egress probe, relay repair and model requests. Ollama models are discovered locally. Cloud keys saved in Model Settings use Windows DPAPI for the current user. Cloud requests go through the protected loopback inlet. Model replies provide diagnostic advice.

Add a gateway model in Model Settings using its HTTPS base URL or full `/chat/completions` URL, the gateway's model ID and its bearer API key. Multiple models at the same API address can share that key. The egress probe reports the address seen by the HTTPS test via Chrome's relay. The DNS row reports the observed resolver address.

In the HUD's detailed view, choose 直连白名单. All local subscriptions share the list, which is stored in Verge's global Merge. The editor accepts exact domains, domain suffixes and single-host IP addresses. Save applies the list to the running core. Chrome uses the same effective rules, and recognized AI destinations keep priority. The list grants direct access in Rule mode.

Drag the HUD by its header or a blank area. Double-click the header to switch between compact and detailed views. The controls and the feedback line stay available in both views; the detailed view adds Agent replies. When docked, the HUD folds into a small tab after the pointer leaves. Settings windows keep it open while they are active. Run `python environment-policy/hud-test.py` on Windows to check the layout and screen coordinates with a local mock backend.

The bridge can restore a missing or factory-default managed extension file from its local bundle. A successfully restored file becomes active when Verge next rebuilds its runtime. Local backups include the private profiles and must stay on the machine. Custom edits are preserved.

The policy requires static proxy nodes with validated protocol and no externally defined chain. Provider-only profiles require further support.
