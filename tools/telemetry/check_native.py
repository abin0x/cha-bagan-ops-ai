"""Run the telemetry check with the pinned Windows binaries and fresh local storage."""

import argparse
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
from urllib.error import HTTPError

from check import METRIC, SERVICE, query, wait_for


REPO = Path(__file__).resolve().parents[2]
CONFIG = REPO / "deploy" / "telemetry"
DEFAULT_RUNTIME = REPO / "backend" / "var" / "telemetry-runtime"
PORTS = (3100, 3200, 4318, 4328, 7946, 8888, 8889, 9090, 9095, 9096, 13133, 17946, 18080)


def binary(runtime, name):
    preferred = runtime / name
    if preferred.is_file():
        return preferred
    matches = list(runtime.rglob(name))
    if len(matches) != 1:
        raise RuntimeError(f"Expected one {name} under {runtime}, found {len(matches)}")
    return matches[0]


def require_free_ports(ports):
    for port in ports:
        with socket.socket() as check:
            try:
                check.bind(("127.0.0.1", port))
            except OSError as exc:
                raise RuntimeError(f"Loopback telemetry port {port} is unavailable") from exc


def component_commands(runtime, run):
    prometheus = run / "prometheus.yaml"
    source = (CONFIG / "prometheus.yaml").read_text(encoding="utf-8")
    if source.count("collector:8889") != 1:
        raise RuntimeError("Expected one Compose Collector scrape target in prometheus.yaml")
    prometheus.write_text(source.replace("collector:8889", "127.0.0.1:8889"), encoding="utf-8")
    return {
        "probe": [sys.executable, "-u", str(REPO / "tools" / "telemetry" / "probe.py")],
        "loki": [str(binary(runtime, "loki-windows-amd64.exe")), "-config.expand-env=true",
                 f"-config.file={CONFIG / 'loki.yaml'}"],
        "tempo": [str(binary(runtime, "tempo.exe")), "-target=all", "-config.expand-env=true",
                  f"-config.file={CONFIG / 'tempo.yaml'}"],
        "collector": [str(binary(runtime, "otelcol-contrib.exe")), f"--config={CONFIG / 'collector.yaml'}"],
        "prometheus": [str(binary(runtime, "prometheus.exe")), f"--config.file={prometheus}",
                       "--web.listen-address=127.0.0.1:9090", "--storage.tsdb.retention.time=96h",
                       f"--storage.tsdb.path={run / 'prometheus-data'}"],
    }


def start_process(name, command, run, cwd, env):
    with (run / f"{name}.log").open("ab") as log:
        return subprocess.Popen(command, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=log,
                                stderr=subprocess.STDOUT, creationflags=subprocess.CREATE_NO_WINDOW)


def outage_check(processes, commands, run, env, origin, verify):
    child = processes["collector"]
    before = max(item["value"] for item in query(origin, "/observations", params={
        "dataset": f"live/{SERVICE}",
    })["metrics"] if item["name"] == METRIC)
    child.terminate()
    child.wait(timeout=10)
    started = time.monotonic()
    try:
        query("http://127.0.0.1:18080", "/sample", post=True)
    except HTTPError as exc:
        if exc.code != 502:
            raise
    else:
        raise RuntimeError("The probe logged success while its Collector was stopped")

    def stale():
        payload = query(origin, "/observations", params={"dataset": f"live/{SERVICE}"})
        metric = payload["coverage"]["metrics"]
        return metric if metric["state"] in ("stale", "missing") else None

    seen = wait_for("Django stale telemetry coverage", 55, stale)
    print(f"PASS Collector unavailable · metric coverage {seen['state']}", flush=True)
    time.sleep(max(0, 90 - (time.monotonic() - started)))
    processes["collector"] = start_process("collector", commands["collector"], run, run, env)
    result = subprocess.run(verify, cwd=REPO, stdin=subprocess.DEVNULL, timeout=240)
    if result.returncode:
        return result.returncode
    current = query(origin, "/observations", params={"dataset": f"live/{SERVICE}"})
    after = max(item["value"] for item in current["metrics"] if item["name"] == METRIC)
    if after != before + 1:
        raise RuntimeError(f"The probe counted {after - before:g} successful samples after one successful retry")
    print(f"PASS 90-second Collector outage and recovery · {before:g} to {after:g}", flush=True)
    return 0


def check(runtime, with_django=False, collector_outage=False):
    backend = REPO / "backend"
    app_port = 18081
    require_free_ports((*PORTS, app_port) if with_django else PORTS)
    runs = backend / "var" / "telemetry-checks"
    runs.mkdir(parents=True, exist_ok=True)
    run = Path(tempfile.mkdtemp(prefix="check-", dir=runs))
    commands = component_commands(runtime, run)
    env = dict(
        os.environ,
        TELEMETRY_BIND="127.0.0.1",
        TELEMETRY_SCRAPE_TARGET="127.0.0.1:18080",
        TELEMETRY_LOKI_URL="http://127.0.0.1:3100/otlp",
        TELEMETRY_TEMPO_URL="http://127.0.0.1:4328",
        OTEL_EXPORTER_OTLP_ENDPOINT="http://127.0.0.1:4318",
        PROBE_BIND="127.0.0.1", PROBE_PORT="18080",
        LOKI_DATA_DIR=(run / "loki-data").as_posix(), TEMPO_DATA_DIR=(run / "tempo-data").as_posix(),
    )
    verify = [sys.executable, "-u", str(REPO / "tools" / "telemetry" / "check.py")]
    app = f"http://127.0.0.1:{app_port}"
    if with_django:
        env.update(
            PORTS_CONFIG=str(backend / "config" / "ports.live.yaml"),
            LIVE_PROMETHEUS_ORIGIN="http://127.0.0.1:9090", LIVE_LOKI_ORIGIN="http://127.0.0.1:3100",
            LIVE_TEMPO_ORIGIN="http://127.0.0.1:3200", DJANGO_DEBUG="0", PYTHONDONTWRITEBYTECODE="1",
            PLATFORM_OTLP_ORIGIN="http://127.0.0.1:4318",
        )
        commands["django"] = [sys.executable, str(backend / "manage.py"), "runserver", f"127.0.0.1:{app_port}", "--noreload"]
        verify.extend(("--app", app, "--platform-tracing"))
    print(f"Telemetry logs and storage · {run}", flush=True)
    processes = {}
    try:
        for name, command in commands.items():
            processes[name] = start_process(name, command, run, backend if name == "django" else run, env)
        result = subprocess.run(verify, cwd=REPO, stdin=subprocess.DEVNULL, timeout=240)
        if result.returncode == 0 and collector_outage:
            return outage_check(processes, commands, run, env, app, verify)
        stopped = [name for name, proc in processes.items() if proc.poll() is not None]
        if stopped:
            print(f"Services exited before cleanup · {', '.join(stopped)}", file=sys.stderr)
        return result.returncode or int(bool(stopped))
    finally:
        for proc in reversed(list(processes.values())):
            if proc.poll() is None:
                proc.terminate()
        for proc in reversed(list(processes.values())):
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime", type=Path, default=DEFAULT_RUNTIME)
    parser.add_argument("--with-django", action="store_true", help="also run the live Django observations check")
    parser.add_argument("--collector-outage", action="store_true", help="also stop the Collector for 90 seconds")
    args = parser.parse_args()
    if sys.platform != "win32":
        parser.error("Use the Compose stack on this operating system")
    if args.collector_outage and not args.with_django:
        parser.error("--collector-outage requires --with-django")
    try:
        return check(args.runtime.resolve(strict=True), args.with_django, args.collector_outage)
    except (OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
        print(f"Native telemetry check failed · {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
