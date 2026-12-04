# R17 failover check without Docker

Run this check from the repository root with Node, the frontend's installed Playwright dependency and a Chromium browser, the backend's installed Python dependencies, and local PostgreSQL and HAProxy binaries. It launches two Django processes and a worker with fresh credentials, an isolated database and dynamically assigned loopback ports. The HAProxy configuration uses the repository's existing health checks, balance and retry policy with loopback addresses in place of Docker networking.

```powershell
$env:R17_BROWSER_PATH = 'C:/path/to/chrome.exe' # Optional with Playwright Chromium installed
node frontend/tools/check-r17-failover.mjs 'C:/path/to/python.exe' 'C:/path/to/postgres/bin' 'C:/path/to/haproxy.exe'
```

The browser signs in as an SRE, starts the rules-based replay of Case L, and confirms the finding. The check stops the replica that received that command and reloads the incident in the same signed-in browser. It checks HAProxy reports the failed server down, then replays the exact command and verifies the original receipt and a single persisted review event. It also checks authenticated reads through a worker outage and recovery, and confirms the restarted replica reopens the same incident and returns to HAProxy's rotation.

After the replica rejoins, the R5 check opens a fresh Case L incident. It submits the same review to both replicas concurrently and expects a single HTTP 202 and an HTTP 200 replay with the original event sequence. Reusing the key with a different rationale must return HTTP 409 and leave the saved review and its event unchanged.

The runner stops the processes it starts and leaves diagnostics under `backend/var/r17-*`. A completed check writes `result.json` with the incident, receipt, replica names, verdict, and time until HAProxy reports the failed replica down. Deterministic reconstruction of a projection from event history needs a separate verification path.
