"""Exercise the dedicated local Compose stack via HAProxy and both live Django API replicas."""
import csv
import http.client
import json
import subprocess
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from http.cookiejar import CookieJar
from pathlib import Path
from threading import Barrier
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPCookieProcessor, Request, build_opener


ROOT = Path(__file__).resolve().parents[2]
PROJECT = "cha-bagan-failover"
DATASET = "advanced/scenario-L"


def compose(*args, source=None):
    return subprocess.run(
        ["docker", "compose", "-p", PROJECT, *args], cwd=ROOT, input=source,
        text=True, capture_output=True, check=True, timeout=60,
    ).stdout.strip()


def address(service, port):
    published = compose("port", service, str(port)).splitlines()[0]
    return "http://127.0.0.1:" + str(int(published.rsplit(":", 1)[1]))


@contextmanager
def suspended(service):
    compose("stop", "--timeout", "0", service)
    try:
        yield
    finally:
        compose("start", service)


def wait_for(description, check, timeout=30):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            result = check()
            if result:
                return result
        except (URLError, TimeoutError, ConnectionError):
            pass
        time.sleep(0.25)
    raise RuntimeError(f"Timed out waiting for {description}.")


class Session:
    def __init__(self, cookies=None):
        self.cookies = cookies if cookies is not None else CookieJar()
        self.opener = build_opener(HTTPCookieProcessor(self.cookies))

    def request(self, origin, path, *, body=None, headers=None, raw=False):
        request = Request(origin + path, data=body, headers=headers or {})
        try:
            response = self.opener.open(request, timeout=4)
        except HTTPError as error:
            response = error
        with response:
            data = response.read()
            if not raw and response.headers.get_content_type() == "application/json":
                data = json.loads(data)
            return response.status, response.headers.get("X-Instance"), data

    def csrf(self):
        return next(cookie.value for cookie in self.cookies if cookie.name == "cb_operator_csrf")

    def login(self, origin, username, password):
        self.request(origin, "/operator/login", raw=True)
        status, _, _ = self.request(
            origin, "/operator/login",
            body=urlencode({"username": username, "password": password, "csrfmiddlewaretoken": self.csrf()}).encode(),
            headers={"Content-Type": "application/x-www-form-urlencoded"}, raw=True,
        )
        if status != 200 or not any(cookie.name == "cb_operator_session" for cookie in self.cookies):
            raise RuntimeError("The probe could not establish a Django session.")

    def _command_request(self, key, dataset):
        return json.dumps({"dataset_id": dataset}).encode(), {
            "Content-Type": "application/json", "X-CSRFToken": self.csrf(), "Idempotency-Key": key,
        }

    def start(self, origin, key, dataset=DATASET):
        body, headers = self._command_request(key, dataset)
        return self.request(origin, "/incidents", body=body, headers=headers)

    def discard_reply(self, origin, key):
        body, headers = self._command_request(key, DATASET)
        request = Request(origin + "/incidents", data=body, headers=headers)
        self.cookies.add_cookie_header(request)
        address = urlsplit(origin)
        connection = http.client.HTTPConnection(address.hostname, address.port, timeout=4)
        try:
            connection.request("POST", "/incidents", body=body, headers=dict(request.header_items()))
        finally:
            connection.close()


def probe_user(username, password):
    compose("exec", "-T", "api1", "python", "manage.py", "shell", source=(
        "from django.contrib.auth.models import Group, User\n"
        f"user = User.objects.create_user(username={username!r}, password={password!r})\n"
        "user.groups.add(Group.objects.get_or_create(name='sre')[0])\n"
    ))


def require(result, message):
    if not result:
        raise RuntimeError(message)


def command_receipt(session, origin, key):
    status, instance, data = session.request(origin, "/commands/" + key)
    return (instance, data) if status == 200 else None


def concurrent_start(session, replicas, key):
    barrier = Barrier(2, timeout=5)

    def submit(origin):
        barrier.wait()
        return Session(session.cookies).start(origin, key)

    with ThreadPoolExecutor(max_workers=2) as pool:
        replies = sorted(pool.map(submit, replicas.values()), key=lambda reply: reply[0])
    (duplicate, peer, replay), (created, original, first) = replies
    require((duplicate, created) == (200, 202) and {peer, original} == set(replicas),
            "Concurrent submissions did not yield one acceptance and one replay on distinct replicas.")
    require(first["id"] == replay["id"] and replay["receipt"] == {**first["receipt"], "replayed": True},
            "Concurrent submissions returned different logical receipts.")
    require(len(replay["jobs"]) == 1 and len(replay["history"]) == 1,
            "The same command queued more than one investigation.")
    _, _, receipt = session.request(replicas[original], f"/commands/{key}?include_attempts=1")
    require([attempt["type"] for attempt in receipt["attempts"]] == ["action_replayed"],
            "The duplicate was not separately audited.")
    return {"original_instance": original, "replay_instance": peer, "receipt": receipt}


def readiness(session, origin, expected):
    status, _, body = session.request(origin, "/readyz")
    return body if status == expected else None


def backend_down(session, haproxy_stats, instance):
    status, _, data = session.request(haproxy_stats, "/;csv", raw=True)
    if status != 200:
        return False
    lines = data.decode().splitlines()
    if not lines:
        return False
    lines[0] = lines[0].removeprefix("# ")
    return any(row["pxname"] == "api" and row["svname"] == instance and row["status"] == "DOWN"
               for row in csv.DictReader(lines))


def exercise():
    replicas = {instance: address(instance, 8000) for instance in ("api1", "api2")}
    ingress = address("haproxy", 8080)
    stats = address("haproxy", 8404)
    name = "failover-" + uuid.uuid4().hex
    password = uuid.uuid4().hex
    probe_user(name, password)
    probe_user(name + "-other", password)
    operator, outsider = Session(), Session()
    operator.login(ingress, name, password)
    outsider.login(ingress, name + "-other", password)

    with suspended("worker"):
        key, lost_key, concurrent_key = (uuid.uuid4().hex for _ in range(3))
        status, accepting_replica, accepted = operator.start(ingress, key)
        require(status == 202 and accepting_replica in replicas, "HAProxy did not route an accepted command.")
        concurrent = concurrent_start(operator, replicas, concurrent_key)
        operator.discard_reply(ingress, lost_key)
        _, lost_receipt = wait_for("receipt after sending a command without reading its reply",
                                   lambda: command_receipt(operator, ingress, lost_key))

        begin = time.monotonic()
        with suspended(accepting_replica):
            wait_for("HAProxy to mark the accepting replica down", lambda: backend_down(operator, stats, accepting_replica))
            failover_seconds = round(time.monotonic() - begin, 3)
            survivor, receipt = wait_for("authenticated receipt on survivor",
                                         lambda: command_receipt(operator, ingress, key))
            require(survivor in replicas and survivor != accepting_replica, "The surviving replica did not serve the receipt.")
            require(receipt["incident_id"] == accepted["id"] and receipt["event_seq"] == accepted["receipt"]["event_seq"],
                    "The recovered receipt did not identify the original command.")
            require(operator.request(ingress, "/incidents/" + accepted["id"])[2]["history"] == accepted["history"],
                    "The incident history changed across failover.")
            require(outsider.request(ingress, "/commands/" + key)[0] == 404,
                    "Another actor retrieved the command receipt.")
            conflict, _, problem = operator.start(ingress, key, "advanced/scenario-I")
            require(conflict == 409 and problem["error"] == "idempotency-conflict", "Changed arguments were accepted.")
            _, _, conflict_receipt = operator.request(ingress, f"/commands/{key}?include_attempts=1")
            require([attempt["type"] for attempt in conflict_receipt["attempts"]] == ["command_conflicted"],
                    "The conflicting request was not separately audited.")
            wait_for("worker degradation with the API still ready",
                     lambda: "worker" in (readiness(operator, ingress, 200) or {}).get("degraded", []))

    def resumed_job():
        status, _, detail = operator.request(ingress, "/incidents/" + accepted["id"])
        if status == 200 and len(detail["jobs"]) == 1 and detail["finding"]:
            return detail["jobs"][0]
        return None

    job = wait_for("the restarted worker to finish the original job", resumed_job)
    with suspended("postgres"):
        for replica in replicas.values():
            wait_for("database outage to make the API unready", lambda: readiness(operator, replica, 503))
    wait_for("the surviving session and receipt after database restart",
             lambda: (command_receipt(operator, ingress, key) or (None, None))[1] == receipt)
    return {
        "project": PROJECT, "dataset": DATASET, "failed_replica": accepting_replica, "survivor": survivor,
        "failover_seconds_including_stop": failover_seconds, "receipt": receipt, "lost_reply_receipt": lost_receipt,
        "concurrent": concurrent, "conflict": problem["error"], "conflict_receipt": conflict_receipt,
        "worker_job_after_restart": job,
        "postgres_restart_receipt_retained": True,
    }


if __name__ == "__main__":
    try:
        print(json.dumps(exercise(), indent=2))
    except FileNotFoundError as error:
        raise SystemExit(f"Docker Compose is required for this probe: {error}") from error
    except subprocess.CalledProcessError as error:
        raise SystemExit(f"Compose command failed: {error.stderr.strip()}") from error
