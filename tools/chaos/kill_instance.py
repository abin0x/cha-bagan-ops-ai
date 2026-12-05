"""Kill one API instance in the middle of an incident and check the platform keeps working (R17).

Run against the Compose stack (HAProxy on :8080, its stats on :8404):

    CHABAGAN_OPERATOR=sre1 CHABAGAN_OPERATOR_PASSWORD=... python tools/chaos/kill_instance.py

What it does, in order:
 1. Reads /healthz through the balancer until both instances have answered (X-Instance).
 2. Signs in as a named SRE and starts an investigation with an idempotency key.
 3. Kills one instance with `docker kill` (no graceful shutdown).
 4. Keeps sending requests through the balancer and records when HAProxy marks the instance
    DOWN, whether any request failed, and that the incident list (the console's read) still loads.
 5. Replays the same start command with the same key: it must be answered from the stored
    receipt, name the same incident, and leave exactly one investigation_queued event.
 6. Starts the instance again and waits until the balancer routes to it.

Exit status 0 when every check holds. `--record FILE` writes the run as Markdown evidence.
The run opens one investigation on a rules dataset, so no hosted model is called.
"""
import argparse
import csv
import http.cookiejar
import io
import json
import os
import subprocess
import sys
import time
import uuid
from datetime import datetime, timezone
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import HTTPCookieProcessor, HTTPRedirectHandler, ProxyHandler, Request, build_opener


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class Run:
    def __init__(self, origin, stats):
        self.origin = origin.rstrip("/")
        self.stats = stats.rstrip("/")
        self.jar = http.cookiejar.CookieJar()
        self.http = build_opener(ProxyHandler({}), HTTPCookieProcessor(self.jar), _NoRedirect())
        self.started = time.monotonic()
        self.lines = []
        self.failures = []

    def log(self, text):
        line = f"[{time.monotonic() - self.started:6.2f}s] {text}"
        self.lines.append(line)
        print(line, flush=True)

    def check(self, ok, text):
        self.log(("PASS " if ok else "FAIL ") + text)
        if not ok:
            self.failures.append(text)
        return ok

    def request(self, path, *, data=None, headers=None, timeout=5):
        request = Request(self.origin + path, data=data, headers={"Accept": "application/json", **(headers or {})})
        try:
            with self.http.open(request, timeout=timeout) as response:
                return response.status, response.headers, response.read()
        except HTTPError as error:
            return error.code, error.headers, error.read()

    def instance(self):
        try:
            status, headers, _ = self.request("/healthz", timeout=3)
            return status, headers.get("X-Instance")
        except (URLError, OSError) as error:
            return None, type(error).__name__

    def server_states(self):
        """HAProxy's view of each API server: UP, DOWN, ... from the stats CSV."""
        with build_opener(ProxyHandler({})).open(self.stats + "/;csv", timeout=3) as response:
            text = response.read().decode("utf-8").lstrip("# ")
        return {row["svname"]: row["status"] for row in csv.DictReader(io.StringIO(text))
                if row["pxname"] == "api" and row["svname"] not in ("FRONTEND", "BACKEND")}

    def csrf(self):
        return next((c.value for c in self.jar if c.name == "cb_operator_csrf"), "")

    def sign_in(self, username, password):
        self.request("/operator/login")
        body = urlencode({"csrfmiddlewaretoken": self.csrf(), "username": username, "password": password,
                          "next": "/operator"}).encode()
        status, _, _ = self.request("/operator/login", data=body, headers={
            "Content-Type": "application/x-www-form-urlencoded", "X-CSRFToken": self.csrf()})
        return status == 302 and any(c.name == "cb_operator_session" for c in self.jar)

    def start(self, dataset, key):
        status, _, body = self.request("/incidents", data=json.dumps({"dataset_id": dataset}).encode(), headers={
            "Content-Type": "application/json", "Idempotency-Key": key, "X-CSRFToken": self.csrf()})
        return status, json.loads(body or b"{}")


def docker(*args):
    return subprocess.run(["docker", *args], capture_output=True, text=True, check=False)


def container_for(service):
    names = docker("ps", "-a", "--filter", f"label=com.docker.compose.service={service}",
                   "--format", "{{.Names}}").stdout.split()
    return names[0] if names else None


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--origin", default="http://localhost:8080", help="the load balancer")
    parser.add_argument("--stats", default="http://localhost:8404", help="HAProxy stats page")
    parser.add_argument("--victim", default="api1", help="Compose service of the instance to kill")
    parser.add_argument("--dataset", default="advanced/scenario-L", help="rules dataset for the investigation")
    parser.add_argument("--window", type=float, default=12.0, help="seconds of traffic after the kill")
    parser.add_argument("--record", help="write the run as Markdown to this file")
    args = parser.parse_args()

    username = os.environ.get("CHABAGAN_OPERATOR", "")
    password = os.environ.get("CHABAGAN_OPERATOR_PASSWORD", "")
    if not username or not password:
        sys.exit("Set CHABAGAN_OPERATOR and CHABAGAN_OPERATOR_PASSWORD to a named SRE account.")
    container = container_for(args.victim)
    if not container:
        sys.exit(f"No container for Compose service {args.victim}.")

    run = Run(args.origin, args.stats)
    run.log(f"start · balancer {args.origin} · victim {args.victim} ({container})")

    seen = set()
    for _ in range(20):
        status, name = run.instance()
        if status == 200:
            seen.add(name)
        if len(seen) >= 2:
            break
    run.check(len(seen) >= 2, f"both instances answer through the balancer: {sorted(seen)}")
    run.check(all(state == "UP" for state in run.server_states().values()), f"HAProxy: {run.server_states()}")

    if not run.check(run.sign_in(username, password), f"signed in as {username}"):
        return finish(run, args)
    key = f"chaos-{uuid.uuid4()}"
    status, first = run.start(args.dataset, key)
    incident = first.get("id")
    run.check(status == 202 and incident, f"investigation started on {args.dataset}: HTTP {status}, incident {incident}")

    killed = docker("kill", container)
    run.check(killed.returncode == 0, f"docker kill {container}")
    kill_at = time.monotonic()

    answers, errors, down_after = [], 0, None
    while time.monotonic() - kill_at < args.window:
        status, name = run.instance()
        if status == 200:
            answers.append(name)
        else:
            errors += 1
        if down_after is None and run.server_states().get(args.victim, "").startswith("DOWN"):
            down_after = time.monotonic() - kill_at
            run.log(f"HAProxy marked {args.victim} DOWN after {down_after:.2f}s")
        time.sleep(0.2)
    survivors = sorted(set(answers))
    run.check(down_after is not None, f"the balancer took {args.victim} out of rotation"
              + (f" after {down_after:.2f}s (checks every 2 s, down after 2 failures)" if down_after else ""))
    run.check(errors == 0, f"{len(answers)} requests during the outage, {errors} failed, answered by {survivors}")
    run.check(args.victim not in survivors, f"no answer came from {args.victim} after the kill")

    status, _, body = run.request("/incidents")
    listed = status == 200 and any(item["id"] == incident for item in json.loads(body)["items"])
    run.check(listed, f"incident list still readable (HTTP {status}) and shows {incident}")

    status, replay = run.start(args.dataset, key)
    receipt = replay.get("receipt") or {}
    run.check(status == 200 and receipt.get("replayed") is True and replay.get("id") == incident,
              f"replayed start with the same key: HTTP {status}, replayed={receipt.get('replayed')}, "
              f"same incident={replay.get('id') == incident}")
    status, _, body = run.request(f"/incidents/{incident}")
    history = json.loads(body).get("history", []) if status == 200 else []
    queued = [event for event in history if event["type"] == "investigation_queued"]
    run.check(len(queued) == 1, f"the command took effect once: {len(queued)} investigation_queued event(s)")

    started = docker("start", container)
    run.check(started.returncode == 0, f"docker start {container}")
    back_at, back = time.monotonic(), None
    while time.monotonic() - back_at < 90:
        status, name = run.instance()
        if status == 200 and name == args.victim:
            back = time.monotonic() - back_at
            break
        time.sleep(0.5)
    run.check(back is not None, f"{args.victim} back in rotation" + (f" after {back:.1f}s" if back else ""))
    return finish(run, args)


def finish(run, args):
    verdict = "PASS" if not run.failures else f"FAIL ({len(run.failures)} check(s))"
    run.log(f"result: {verdict}")
    if args.record:
        stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
        with open(args.record, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(f"# Instance kill run, {stamp}\n\n`python tools/chaos/kill_instance.py`"
                         f" · victim `{args.victim}` · dataset `{args.dataset}` · result **{verdict}**\n\n```text\n")
            handle.write("\n".join(run.lines) + "\n```\n")
    return 0 if not run.failures else 1


if __name__ == "__main__":
    sys.exit(main())
