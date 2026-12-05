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
MAIN = "refs/heads/main"
CONNECTIONS = "trafficPolicy.connectionPool.tcp.maxConnections"
PENDING = "trafficPolicy.connectionPool.http.http1MaxPendingRequests"
# field: (change, value the change set, value before it). A reviewed plan may set another
# value than the one before the change, when a person edited it.
FIELDS = {
    CONNECTIONS: ("CFG-014", 20, 200),
    PENDING: ("CFG-014b", 10, 1024),
}
LIMIT = re.compile(r"[1-9][0-9]{0,4}|100000")      # what the controller applies: 1 to 100000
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


def _read_manifest(repo: Path, revision: str) -> dict:
    content = _manifest_at(repo, revision)
    try:
        document = yaml.safe_load(content) if content is not None else None
    except yaml.YAMLError:
        document = None
    if not isinstance(document, dict):
        raise RecoveryTargetError("invalid-manifest", "The revision has no valid controlled manifest.")
    return document


def _tree(repo: Path, manifest: dict, base: str | None = None) -> str:
    blob = _git(repo, "hash-object", "-w", "--stdin", data=_manifest_bytes(manifest)).decode().strip()
    with tempfile.TemporaryDirectory(dir=repo) as temp:
        index = Path(temp) / "index"
        if base is not None:
            _git(repo, "read-tree", base, index=index)
        _git(repo, "update-index", "--add", "--cacheinfo", f"100644,{blob},{MANIFEST_PATH}", index=index)
        return _git(repo, "write-tree", index=index).decode().strip()


def _validated_patch(patch: list[dict]) -> dict[str, int]:
    """The limits the patch sets, by field. Every field but the value must be the reviewed
    one; the value is a whole number the controller applies and differs from the faulty one."""
    seen = {}
    if not isinstance(patch, list) or len(patch) != len(FIELDS):
        raise RecoveryTargetError("target-scope", "The controlled target requires both reviewed ledger limits.")
    for change in patch:
        if not isinstance(change, dict) or not isinstance(change.get("field"), str):
            raise RecoveryTargetError("target-scope", "The proposed patch exceeds the controlled target scope.")
        field = change["field"]
        expected = FIELDS.get(field)
        if expected is None or field in seen:
            raise RecoveryTargetError("target-scope", "The proposed patch exceeds the controlled target scope.")
        change_id, faulty, _ = expected
        value = change.get("to_value")
        if not isinstance(value, str) or not LIMIT.fullmatch(value) or int(value) == faulty:
            raise RecoveryTargetError("target-scope", f"{field} must change to a whole number from 1 to 100000 "
                                                      f"other than {faulty}.")
        allowed = {
            "change_id": change_id, "target": TARGET, "field": field, "from_value": str(faulty),
            "to_value": value, "base_revision": SOURCE_REVISION, "repository": SOURCE_REPOSITORY,
            "path": MANIFEST_PATH, "object_kind": OBJECT_KIND,
        }
        if change != allowed:
            raise RecoveryTargetError("target-scope", "The proposed patch exceeds the controlled target scope.")
        seen[field] = int(value)
    return seen


def _planned_at(repo: Path, head: str) -> dict | None:
    """The manifest the pull request records that it sets. A pull request recorded without
    its limits sets the values before the change."""
    try:
        metadata = json.loads(_git(repo, "show", "-s", "--format=%B", head))
        if "limits" not in metadata:
            return RECOVERED
        values = (metadata["limits"][CONNECTIONS], metadata["limits"][PENDING])
    except (KeyError, TypeError, ValueError):
        return None
    if any(type(value) is not int or not LIMIT.fullmatch(str(value)) for value in values):
        return None
    return _manifest(*values)


def _cause_removed(manifest: dict) -> bool:
    """The faulty change no longer holds: both limits are above the values it set."""
    try:
        pool = manifest["spec"]["trafficPolicy"]["connectionPool"]
        values = (pool["tcp"]["maxConnections"], pool["http"]["http1MaxPendingRequests"])
    except (KeyError, TypeError):
        return False
    if any(type(value) is not int for value in values) or manifest != _manifest(*values):
        return False
    return values[0] > FIELDS[CONNECTIONS][1] and values[1] > FIELDS[PENDING][1]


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
                baseline = _git(created, "commit-tree", _tree(created, BASELINE), "-m",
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
        limits = _validated_patch(patch)
        if type(plan_revision) is not int or plan_revision < 1 or not effect_id:
            raise RecoveryTargetError("invalid-release", "The release requires a revision and stable effect ID.")
        repo = self._repository(incident_id)
        self._init_repository(repo)
        pr_id = "pr-" + _hash(str(effect_id).encode("utf-8"))[:32]
        head_ref = _pull_ref(pr_id, "head")
        if _resolve(repo, head_ref) is None:
            base = _resolve(repo, MAIN)
            if base is None or _manifest_at(repo, base) != _manifest_bytes(BASELINE):
                raise RecoveryTargetError("stale-target", "The controlled target differs from the reviewed baseline.")
            metadata = json.dumps({"pr_id": pr_id, "plan_revision": plan_revision, "limits": limits}, sort_keys=True)
            planned = _manifest(limits[CONNECTIONS], limits[PENDING])
            head = _git(repo, "commit-tree", _tree(repo, planned, base), "-p", base, "-m", metadata).decode().strip()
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
            if metadata["pr_id"] != pr_id or type(plan_revision) is not int or plan_revision < 1:
                raise ValueError
        except (KeyError, TypeError, ValueError):
            raise RecoveryTargetError("stale-pull-request", "The pull request head has invalid provenance.") from None
        diff = _git(repo, "-c", "diff.algorithm=myers", "diff", "--no-ext-diff", "--no-textconv", "--no-color",
                    "--binary", "--full-index", "--src-prefix=a/", "--dst-prefix=b/", base, head, "--")
        return {
            "pr_id": pr_id, "repository": f"{MODE}/{incident_id}", "target": TARGET,
            "plan_revision": plan_revision, "base_sha": base, "head_sha": head, "diff_digest": _hash(diff),
            "diff": diff.decode("utf-8", errors="replace"), "source_repository": SOURCE_REPOSITORY,
            "source_revision": SOURCE_REVISION, "path": MANIFEST_PATH, "mode": MODE,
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
                changed[1:] == [MANIFEST_PATH.encode(), b""]
                and changed[0].startswith(b":100644 100644 ")
                and changed[0].endswith(b" M")
            ),
            "reviewed_ledger_limits": (
                _manifest_at(repo, base) == _manifest_bytes(BASELINE)
                and (planned := _planned_at(repo, head)) is not None
                and _manifest_at(repo, head) == _manifest_bytes(planned)
            ),
        }
        return {**{key: actual[key] for key in PR_BINDING_FIELDS},
                "status": "passed" if all(checks.values()) else "failed", "checks": checks}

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

    def controller_tick(self, incident_id: str, now: datetime) -> None:
        repo = self._repository(incident_id)
        revision = _resolve(repo, MAIN)
        if revision is not None:
            manifest = _read_manifest(repo, revision)
            controller.tick(repo, revision, manifest, now, cause_removed=_cause_removed(manifest))

    def observe_applied(self, incident_id: str) -> dict | None:
        return controller.observed_application(self._repository(incident_id))

    def payment_samples(self, incident_id: str) -> list[dict]:
        return controller.observed_payments(self._repository(incident_id))

    def observe_recovery(self, incident_id: str) -> tuple[dict | None, list[dict]]:
        return controller.observed_recovery(self._repository(incident_id))
