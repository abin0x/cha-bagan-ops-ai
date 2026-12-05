"""An isolated Git repository and pull-request provider for the corrected A exercise."""

import hashlib
import json
import os
import re
import subprocess
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Mapping

import yaml

from core.ports.remediation import PR_BINDING_FIELDS, RecoveryTargetError

from . import controller


MODE = "controlled-local-git"
SOURCE_REPOSITORY = "infra/mesh"
SOURCE_REVISION = "a41f9c2"
TARGET = "ledger-service"
OBJECT_KIND = "DestinationRule"
MANIFEST_PATH = "destinationrules/ledger-service.yaml"
RETRY_PATH = "virtualservices/payments-api.yaml"
RETRY_FIELD = "spec.http[0].retries.attempts"
RETRY_CHANGE_ID = "controlled:retry-policy"
MAIN = "refs/heads/main"
FIELDS = {
    "trafficPolicy.connectionPool.tcp.maxConnections": ("CFG-014", 20, 200),
    "trafficPolicy.connectionPool.http.http1MaxPendingRequests": ("CFG-014b", 10, 1024),
}
ZERO_SHA = "0" * 40
OBJECT_ID = re.compile(r"[0-9a-f]{40}")
PULL_ID = re.compile(r"pr-[0-9a-f]{32}")


def _git(repo: Path, *args: str, data: bytes | None = None, index: Path | None = None,
         allow_failure: bool = False) -> bytes | None:
    env = {key: value for key, value in os.environ.items() if not key.upper().startswith("GIT_")}
    env.update({
        "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull, "GIT_TERMINAL_PROMPT": "0",
        "GIT_NO_REPLACE_OBJECTS": "1",
        "GIT_AUTHOR_NAME": "Controlled recovery", "GIT_AUTHOR_EMAIL": "controlled-recovery@example.invalid",
        "GIT_COMMITTER_NAME": "Controlled recovery", "GIT_COMMITTER_EMAIL": "controlled-recovery@example.invalid",
    })
    if index is not None:
        env["GIT_INDEX_FILE"] = str(index)
    # Git for Windows has an independent length limit for an absolute --git-dir.
    initializing = args[0] == "init"
    git_dir = repo.name if initializing else "."
    try:
        result = subprocess.run(
            ["git", f"--git-dir={git_dir}", "-c", "core.hooksPath=" + os.devnull,
             "-c", "core.longpaths=true", *args],
            input=data, capture_output=True, check=False, timeout=15, env=env,
            cwd=repo.parent if initializing else repo,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise RecoveryTargetError("git-unavailable", "The controlled Git target is unavailable.",
                                  retryable=True) from error
    if result.returncode == 0:
        return result.stdout
    if allow_failure:
        return None
    raise RecoveryTargetError("git-operation-failed", "The controlled Git operation failed.", retryable=True)


def _hash(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _resolve(repo: Path, ref: str) -> str | None:
    if not repo.is_dir():
        return None
    result = _git(repo, "rev-parse", "--verify", "--quiet", ref, allow_failure=True)
    return result.decode().strip() if result is not None else None


def _manifest(connections: int, pending: int) -> dict:
    return {
        "apiVersion": "networking.istio.io/v1",
        "kind": OBJECT_KIND,
        "metadata": {"name": TARGET},
        "spec": {
            "host": TARGET,
            "trafficPolicy": {"connectionPool": {
                "tcp": {"maxConnections": connections}, "http": {"http1MaxPendingRequests": pending},
            }},
        },
    }


BASELINE = _manifest(20, 10)
RECOVERED = _manifest(200, 1024)


def _manifest_at(repo: Path, revision: str) -> bytes | None:
    if not OBJECT_ID.fullmatch(revision):
        raise RecoveryTargetError("invalid-revision", "The controlled target has an invalid Git revision.")
    return _git(repo, "show", f"{revision}:{MANIFEST_PATH}", allow_failure=True)


def _manifest_bytes(manifest: dict) -> bytes:
    return yaml.safe_dump(manifest, sort_keys=False).encode("utf-8")


def _retry_manifest(attempts):
    return {"apiVersion": "networking.istio.io/v1", "kind": "VirtualService",
            "metadata": {"name": "payments-api"}, "spec": {"hosts": ["payments-api"],
            "http": [{"retries": {"attempts": attempts}, "route": [{"destination": {"host": TARGET}}]}]}}


def _retry_file(repo, revision):
    return _git(repo, "show", f"{revision}:{RETRY_PATH}", allow_failure=True)


def _retry_patch(revision):
    return {"change_id": RETRY_CHANGE_ID, "target": "payments-api", "field": RETRY_FIELD,
            "from_value": "2", "to_value": "0", "base_revision": revision, "repository": SOURCE_REPOSITORY,
            "path": RETRY_PATH, "object_kind": "VirtualService"}


def _read_manifest(repo: Path, revision: str) -> dict:
    content = _manifest_at(repo, revision)
    try:
        document = yaml.safe_load(content) if content is not None else None
    except yaml.YAMLError:
        document = None
    if not isinstance(document, dict):
        raise RecoveryTargetError("invalid-manifest", "The revision has no valid controlled manifest.")
    return document


def _tree(repo: Path, manifest: dict, base: str | None = None, *, path: str = MANIFEST_PATH) -> str:
    blob = _git(repo, "hash-object", "-w", "--stdin", data=_manifest_bytes(manifest)).decode().strip()
    with tempfile.TemporaryDirectory(dir=repo) as temp:
        index = Path(temp) / "index"
        if base is not None:
            _git(repo, "read-tree", base, index=index)
        _git(repo, "update-index", "--add", "--cacheinfo", f"100644,{blob},{path}", index=index)
        return _git(repo, "write-tree", index=index).decode().strip()


def _validated_patch(patch: list[dict]) -> None:
    seen = set()
    if isinstance(patch, list) and len(patch) == 1 and isinstance(patch[0], dict):
        revision = patch[0].get("base_revision")
        if isinstance(revision, str) and OBJECT_ID.fullmatch(revision) and patch[0] == _retry_patch(revision):
            return
    if not isinstance(patch, list) or len(patch) != len(FIELDS):
        raise RecoveryTargetError("target-scope", "The controlled target requires both reviewed ledger limits.")
    for change in patch:
        if not isinstance(change, dict) or not isinstance(change.get("field"), str):
            raise RecoveryTargetError("target-scope", "The proposed patch exceeds the controlled target scope.")
        field = change["field"]
        expected = FIELDS.get(field)
        if expected is None or field in seen:
            raise RecoveryTargetError("target-scope", "The proposed patch exceeds the controlled target scope.")
        change_id, before, after = expected
        allowed = {
            "change_id": change_id, "target": TARGET, "field": field, "from_value": str(before),
            "to_value": str(after), "base_revision": SOURCE_REVISION, "repository": SOURCE_REPOSITORY,
            "path": MANIFEST_PATH, "object_kind": OBJECT_KIND,
        }
        if change != allowed:
            raise RecoveryTargetError("target-scope", "The proposed patch exceeds the controlled target scope.")
        seen.add(field)


def _pull_ref(pr_id: str, field: str) -> str:
    if not isinstance(pr_id, str) or not PULL_ID.fullmatch(pr_id):
        raise RecoveryTargetError("pull-request-missing", "The controlled pull request does not exist.")
    return f"refs/cha-bagan/pull/{pr_id}/{field}"


def _same_binding(actual: Mapping, approved: Mapping, *, merged: bool = False) -> None:
    if any(actual[key] != approved.get(key) for key in PR_BINDING_FIELDS):
        if merged:
            raise RecoveryTargetError("merge-receipt-mismatch", "The recorded merge differs from this H2 review.")
        raise RecoveryTargetError("pull-request-changed", "The actual pull request requires a fresh H2 review.")


class LocalGitRecovery:
    """Run real Git operations without remotes on one purpose-built repository per incident."""

    def __init__(self, root: Path):
        self.root = Path(root).resolve()

    def _repository(self, incident_id: str) -> Path:
        return self.root / _hash(str(incident_id).encode("utf-8"))[:32]

    @staticmethod
    def validate_patch(patch: list[dict]) -> None:
        _validated_patch(patch)

    def _init_repository(self, repo: Path) -> None:
        if repo.is_dir():
            return
        try:
            self.root.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(dir=self.root) as temp:
                created = Path(temp) / "target.git"
                _git(created, "init", "--bare", "--object-format=sha1", "--initial-branch=main", "--template=")
                initialized = _tree(created, _retry_manifest(0), _tree(created, BASELINE), path=RETRY_PATH)
                original = _git(created, "commit-tree", initialized, "-m", "Controlled retry policy baseline").decode().strip()
                baseline = _git(created, "commit-tree", _tree(created, _retry_manifest(2), original, path=RETRY_PATH),
                                "-p", original, "-m",
                                f"Mirror corrected A source {SOURCE_REPOSITORY}@{SOURCE_REVISION}").decode().strip()
                _git(created, "update-ref", MAIN, baseline, ZERO_SHA)
                try:
                    created.rename(repo)
                except OSError:
                    if not repo.is_dir():
                        raise
        except OSError as error:
            raise RecoveryTargetError("git-unavailable", "The controlled Git repository could not be initialized.",
                                      retryable=True) from error

    def open_pull_request(self, incident_id: str, effect_id: str, plan_revision: int, patch: list[dict]) -> dict:
        self.validate_patch(patch)
        if type(plan_revision) is not int or plan_revision < 1 or not effect_id:
            raise RecoveryTargetError("invalid-release", "The release requires a revision and stable effect ID.")
        repo = self._repository(incident_id)
        self._init_repository(repo)
        pr_id = "pr-" + _hash(str(effect_id).encode("utf-8"))[:32]
        head_ref = _pull_ref(pr_id, "head")
        if _resolve(repo, head_ref) is None:
            base = _resolve(repo, MAIN)
            if base is None:
                raise RecoveryTargetError("stale-target", "The controlled target has no current revision.")
            retry_policy = patch[0]["path"] == RETRY_PATH
            if retry_policy:
                if (_manifest_at(repo, base) != _manifest_bytes(RECOVERED)
                        or _retry_file(repo, base) != _manifest_bytes(_retry_manifest(2))
                        or patch[0]["base_revision"] != self._retry_revision(repo, base)):
                    raise RecoveryTargetError("stale-target", "The observed retry configuration changed.")
                tree = _tree(repo, _retry_manifest(0), base, path=RETRY_PATH)
            elif _manifest_at(repo, base) != _manifest_bytes(BASELINE):
                raise RecoveryTargetError("stale-target", "The controlled target differs from the reviewed baseline.")
            else:
                tree = _tree(repo, RECOVERED, base)
            metadata = json.dumps({"pr_id": pr_id, "plan_revision": plan_revision, "path": patch[0]["path"],
                                   "source_revision": patch[0]["base_revision"]}, sort_keys=True)
            head = _git(repo, "commit-tree", tree, "-p", base, "-m", metadata).decode().strip()
            transaction = f"start\nverify {MAIN} {base}\ncreate {head_ref} {head}\nprepare\ncommit\n"
            result = _git(repo, "update-ref", "--stdin", data=transaction.encode(), allow_failure=True)
            if result is None and _resolve(repo, head_ref) is None:
                if _resolve(repo, MAIN) == base:
                    raise RecoveryTargetError("git-operation-failed", "The pull request could not be saved.",
                                              retryable=True)
                raise RecoveryTargetError("stale-target", "The target advanced while the pull request was prepared.")
        preview = self.inspect_pull_request(incident_id, pr_id)
        if preview["plan_revision"] != plan_revision:
            raise RecoveryTargetError("release-conflict", "The effect ID already identifies a different plan revision.")
        return preview

    def lookup_pull_request(self, incident_id: str, effect_id: str) -> dict | None:
        pr_id = "pr-" + _hash(str(effect_id).encode("utf-8"))[:32]
        try:
            return self.inspect_pull_request(incident_id, pr_id)
        except RecoveryTargetError as error:
            if error.code != "pull-request-missing":
                raise
            return None

    def inspect_pull_request(self, incident_id: str, pr_id: str) -> dict:
        repo = self._repository(incident_id)
        merged = _resolve(repo, _pull_ref(pr_id, "merged"))
        head = merged or _resolve(repo, _pull_ref(pr_id, "head"))
        if head is None:
            raise RecoveryTargetError("pull-request-missing", "The controlled pull request does not exist.")
        base = _resolve(repo, f"{head}^1") if merged else _resolve(repo, MAIN)
        if base is None:
            raise RecoveryTargetError("stale-target", "The controlled pull request has no valid base.")
        message = _git(repo, "show", "-s", "--format=%B", head)
        try:
            metadata = json.loads(message)
            plan_revision = metadata["plan_revision"]
            path = metadata.get("path", MANIFEST_PATH)
            if metadata["pr_id"] != pr_id or type(plan_revision) is not int or plan_revision < 1:
                raise ValueError
            if path not in (MANIFEST_PATH, RETRY_PATH):
                raise ValueError
        except (KeyError, TypeError, ValueError):
            raise RecoveryTargetError("stale-pull-request", "The pull request head has invalid provenance.") from None
        diff = _git(repo, "-c", "diff.algorithm=myers", "diff", "--no-ext-diff", "--no-textconv", "--no-color",
                    "--binary", "--full-index", "--src-prefix=a/", "--dst-prefix=b/", base, head, "--")
        return {
            "pr_id": pr_id, "repository": f"{MODE}/{incident_id}", "target": "payments-api" if path == RETRY_PATH else TARGET,
            "plan_revision": plan_revision, "base_sha": base, "head_sha": head, "diff_digest": _hash(diff),
            "diff": diff.decode("utf-8", errors="replace"), "source_repository": SOURCE_REPOSITORY,
            "source_revision": metadata.get("source_revision", SOURCE_REVISION), "path": path, "mode": MODE,
        }

    def check_ci(self, incident_id: str, approved_pr: Mapping) -> dict:
        actual = self.inspect_pull_request(incident_id, approved_pr.get("pr_id"))
        _same_binding(actual, approved_pr)
        repo = self._repository(incident_id)
        base, head = actual["base_sha"], actual["head_sha"]
        parents = _git(repo, "rev-list", "--parents", "-n", "1", head).decode().split()[1:]
        changed = _git(repo, "diff-tree", "--no-commit-id", "-r", "--raw", "--no-renames", "-z",
                       base, head).split(b"\0")
        checks = {
            "reviewed_parent": parents == [base],
            "single_reviewed_file": (
                changed[1:] == [actual["path"].encode(), b""]
                and changed[0].startswith(b":100644 100644 ")
                and changed[0].endswith(b" M")
            ),
        }
        if actual["path"] == RETRY_PATH:
            checks["reviewed_retry_policy"] = (
                _manifest_at(repo, base) == _manifest_bytes(RECOVERED)
                and _retry_file(repo, base) == _manifest_bytes(_retry_manifest(2))
                and _retry_file(repo, head) == _manifest_bytes(_retry_manifest(0))
                and actual["source_revision"] == self._retry_revision(repo, base))
        else:
            checks["reviewed_ledger_limits"] = (
                _manifest_at(repo, base) == _manifest_bytes(BASELINE)
                and _manifest_at(repo, head) == _manifest_bytes(RECOVERED))
        return {**{key: actual[key] for key in PR_BINDING_FIELDS},
                "status": "passed" if all(checks.values()) else "failed", "checks": checks}

    def rehearse(self, incident_id, pr, *, merchants=(), retry_storm=False):
        """Replay identical synthetic arrivals against two immutable trees, without advancing Git or the controller."""
        repo = self._repository(incident_id)
        def simulate(revision):
            limits = controller._limits(_read_manifest(repo, revision))
            retry_active = retry_storm and _retry_file(repo, revision) == _manifest_bytes(_retry_manifest(2))
            return controller._probe(*limits, merchants, retry_active)

        base, head = simulate(pr["base_sha"]), simulate(pr["head_sha"])
        scopes = []
        for name, before, after in [(controller.SCOPE, base, head), *(
                (name, base["merchants"][name], head["merchants"][name]) for name in merchants)]:
            delta = before["failed"] * after["eligible"] - after["failed"] * before["eligible"]
            scopes.append({"scope": name, "before_failed": before["failed"], "before_eligible": before["eligible"],
                           "after_failed": after["failed"], "after_eligible": after["eligible"],
                           "verdict": "better" if delta > 0 else "worse" if delta < 0 else "tie"})
        verdicts = {item["verdict"] for item in scopes}
        return {"profile": "controlled synthetic payment rehearsal", "base_sha": pr["base_sha"],
                "head_sha": pr["head_sha"], "diff_digest": pr["diff_digest"], "scopes": scopes,
                "verdict": "worse" if "worse" in verdicts else "better" if "better" in verdicts else "tie"}

    def lookup_merge(self, incident_id: str, approved_pr: Mapping) -> dict | None:
        repo = self._repository(incident_id)
        pr_id = approved_pr.get("pr_id")
        revision = _resolve(repo, _pull_ref(pr_id, "merged"))
        if revision is None:
            return None
        _same_binding(self.inspect_pull_request(incident_id, pr_id), approved_pr, merged=True)
        return {"revision": revision, "replayed": True}

    def merge(self, incident_id: str, approved_pr: Mapping, *, expires_at: datetime | None = None) -> dict:
        completed = self.lookup_merge(incident_id, approved_pr)
        if completed is not None:
            return completed
        if self.check_ci(incident_id, approved_pr)["status"] != "passed":
            raise RecoveryTargetError("ci-failed", "The controlled CI checks did not pass for the approved change.")
        repo = self._repository(incident_id)
        pr_id = approved_pr["pr_id"]
        head, base = approved_pr["head_sha"], approved_pr["base_sha"]
        verify_head = f"verify {_pull_ref(pr_id, 'head')} {head}\n"
        update_main = f"update {MAIN} {head} {base}\n"
        create_receipt = f"create {_pull_ref(pr_id, 'merged')} {head}\n"
        transaction = f"start\n{verify_head}{update_main}{create_receipt}prepare\ncommit\n"
        if expires_at is not None and datetime.now(timezone.utc) >= expires_at:
            raise RecoveryTargetError("approval-expired", "H2 approval expired before the controlled merge.")
        result = _git(repo, "update-ref", "--stdin", data=transaction.encode(), allow_failure=True)
        if result is not None:
            return {"revision": head, "replayed": False}
        completed = self.lookup_merge(incident_id, approved_pr)
        if completed is not None:
            return completed
        _same_binding(self.inspect_pull_request(incident_id, pr_id), approved_pr)
        raise RecoveryTargetError("git-operation-failed", "The controlled merge could not be saved.", retryable=True)

    @staticmethod
    def _retry_revision(repo, revision):
        return _git(repo, "log", "-1", "--format=%H", revision, "--", RETRY_PATH).decode().strip()

    def retry_change(self, incident_id: str, applied: dict):
        """Return the actual historical Git change present in the observed post-apply tree."""
        repo = self._repository(incident_id)
        revision = self._retry_revision(repo, applied["revision"])
        if (not revision or _retry_file(repo, applied["revision"]) != _manifest_bytes(_retry_manifest(2))
                or _retry_file(repo, revision + "^") != _manifest_bytes(_retry_manifest(0))):
            return None
        return {"id": RETRY_CHANGE_ID, "kind": "change", "source": "git", "repository": SOURCE_REPOSITORY,
                "path": RETRY_PATH, "object_kind": "VirtualService", "object_name": "payments-api",
                "field": RETRY_FIELD, "previous_value": "0", "current_value": "2", "commit_sha": revision,
                "synced_at": applied["observed_at"], "source_profile": "controlled-local-git"}

    def controller_tick(self, incident_id: str, now: datetime, *, merchants=(), retry_storm=False) -> None:
        repo = self._repository(incident_id)
        revision = _resolve(repo, MAIN)
        if revision is not None:
            manifest = _read_manifest(repo, revision)
            retry_active = retry_storm and _retry_file(repo, revision) == _manifest_bytes(_retry_manifest(2))
            controller.tick(repo, revision, manifest, now, cause_removed=manifest == RECOVERED,
                            merchants=merchants, retry_active=retry_active)

    def observe_applied(self, incident_id: str) -> dict | None:
        return controller.observed_application(self._repository(incident_id))

    def payment_samples(self, incident_id: str) -> list[dict]:
        return controller.observed_payments(self._repository(incident_id))

    def observe_recovery(self, incident_id: str) -> tuple[dict | None, list[dict]]:
        return controller.observed_recovery(self._repository(incident_id))
