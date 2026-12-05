"""Make a platform alert fire and clear on the running stack, and record both notifications (R13).

Needs the monitoring overlay (docs/monitoring.md): Prometheus on :9090 with the platform rules,
Alertmanager and the local alert receiver. The drill stops the worker, waits for
ChaBaganWorkerStalled to fire and its notification to reach the receiver, checks that the API
stays ready with the worker reported degraded, starts the worker again and waits for the
alert to clear and the resolved notification.

    python tools/chaos/alert_drill.py --record docs/evidence/alert-drill.md

Exit status 0 when every check holds.
"""
import argparse
import json
import subprocess
import sys
import time
from datetime import datetime, timezone
from urllib.request import ProxyHandler, Request, build_opener

ALERT = "ChaBaganWorkerStalled"
HTTP = build_opener(ProxyHandler({}))


def get(url):
    with HTTP.open(Request(url, headers={"Accept": "application/json"}), timeout=4) as response:
        return response.status, json.load(response)


def docker(*args):
    return subprocess.run(["docker", *args], capture_output=True, text=True, check=False)


def container_for(service):
    names = docker("ps", "-a", "--filter", f"label=com.docker.compose.service={service}",
                   "--format", "{{.Names}}").stdout.split()
    return names[0] if names else None


class Drill:
    def __init__(self, prometheus):
        self.prometheus = prometheus.rstrip("/")
        self.started = time.monotonic()
        self.lines, self.failures = [], []

    def log(self, text):
        line = f"[{time.monotonic() - self.started:6.1f}s] {text}"
        self.lines.append(line)
        print(line, flush=True)

    def check(self, ok, text):
        self.log(("PASS " if ok else "FAIL ") + text)
        if not ok:
            self.failures.append(text)
        return ok

    def alert_state(self):
        _, body = get(self.prometheus + "/api/v1/alerts")
        states = [a["state"] for a in body["data"]["alerts"] if a["labels"].get("alertname") == ALERT]
        return states[0] if states else "inactive"

    def wait(self, want, timeout):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            state = self.alert_state()
            if state == want:
                return True
            time.sleep(1)
        return False


def notices(receiver, since):
    """The receiver's logged notifications for the alert since a time, as (status, startsAt)."""
    out = []
    for line in docker("logs", "--since", since, receiver).stdout.splitlines():
        try:
            body = json.loads(line)
        except ValueError:
            continue
        for alert in body.get("alerts", []):
            if alert["labels"].get("alertname") == ALERT:
                out.append((alert["status"], alert["starts_at"], alert["ends_at"]))
    return out


def wait_notice(receiver, since, status, timeout):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        found = [n for n in notices(receiver, since) if n[0] == status]
        if found:
            return found[-1]
        time.sleep(1)
    return None


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--prometheus", default="http://127.0.0.1:9090")
    parser.add_argument("--origin", default="http://localhost:8080", help="the load balancer")
    parser.add_argument("--record", help="write the run as Markdown to this file")
    args = parser.parse_args()

    worker, receiver = container_for("worker"), container_for("alert-receiver")
    if not worker or not receiver:
        sys.exit("Start the stack with the monitoring overlay first (docs/monitoring.md).")
    drill = Drill(args.prometheus)
    _, rules = get(args.prometheus + "/api/v1/rules")
    names = {rule["name"] for group in rules["data"]["groups"] for rule in group["rules"]}
    drill.check(ALERT in names, f"Prometheus has loaded the platform rules: {sorted(names)}")
    drill.check(drill.alert_state() == "inactive", f"{ALERT} is inactive before the drill")

    since = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    drill.check(docker("stop", worker).returncode == 0, f"docker stop {worker}")
    stopped = time.monotonic()
    drill.check(drill.wait("firing", 60), f"{ALERT} firing {time.monotonic() - stopped:.1f}s after the worker "
                                          "stopped (stale after 10 s, held 4 s)")
    fired = wait_notice(receiver, since, "firing", 30)
    drill.check(fired is not None, f"firing notification reached the receiver: {fired}")
    status, ready = get(args.origin + "/readyz")
    drill.check(status == 200 and ready["status"] == "ready" and "worker" in ready["degraded"],
                f"API still ready through the balancer, worker reported degraded: "
                f"{ready['status']} on {ready['instance']}, degraded={ready['degraded']}")

    drill.check(docker("start", worker).returncode == 0, f"docker start {worker}")
    restarted = time.monotonic()
    drill.check(drill.wait("inactive", 60), f"{ALERT} cleared {time.monotonic() - restarted:.1f}s after the "
                                            "worker started")
    resolved = wait_notice(receiver, since, "resolved", 30)
    drill.check(resolved is not None, f"resolved notification reached the receiver: {resolved}")

    verdict = "PASS" if not drill.failures else f"FAIL ({len(drill.failures)} check(s))"
    drill.log(f"result: {verdict}")
    if args.record:
        stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
        with open(args.record, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(f"# Alert drill, {stamp}\n\n`python tools/chaos/alert_drill.py` · alert `{ALERT}`"
                         f" · result **{verdict}**\n\n```text\n" + "\n".join(drill.lines) + "\n```\n")
    return 0 if not drill.failures else 1


if __name__ == "__main__":
    sys.exit(main())
