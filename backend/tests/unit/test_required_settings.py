"""The platform does not start on fallback secrets."""
import os
import subprocess
import sys
from pathlib import Path

import pytest

from config.env import MissingSetting, load_env_file, required, worker_openai_settings

ROOT = Path(__file__).resolve().parents[2]
COMPLETE = {"DJANGO_SECRET_KEY": "k", "DB_NAME": "n", "DB_USER": "u", "DB_PASSWORD": "p"}


def start_settings(tmp_path, variables):
    """Import the settings in a fresh interpreter with exactly these variables."""
    empty = tmp_path / "empty.env"
    empty.write_text("", encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if k not in COMPLETE}
    env.update(variables, ENV_FILE=str(empty))
    return subprocess.run(
        [sys.executable, "-c", "import config.settings"], cwd=ROOT, env=env, capture_output=True, text=True
    )


def test_settings_load_when_every_required_variable_is_set(tmp_path):
    assert start_settings(tmp_path, COMPLETE).returncode == 0


@pytest.mark.parametrize("missing", sorted(COMPLETE))
def test_start_fails_and_names_the_missing_variable(tmp_path, missing):
    result = start_settings(tmp_path, {k: v for k, v in COMPLETE.items() if k != missing})
    assert result.returncode != 0
    assert f"Required environment variable {missing} is not set" in result.stderr


@pytest.mark.parametrize("name", ["DJANGO_SECRET_KEY", "DB_PASSWORD"])
def test_the_placeholder_counts_as_missing(tmp_path, name):
    result = start_settings(tmp_path, {**COMPLETE, name: "CHANGE_ME"})
    assert result.returncode != 0
    assert name in result.stderr


def test_error_message_never_contains_a_value(monkeypatch):
    monkeypatch.setenv("SOME_SECRET", "CHANGE_ME")
    with pytest.raises(MissingSetting) as failure:
        required("SOME_SECRET")
    assert "SOME_SECRET" in str(failure.value)


def test_env_file_does_not_override_the_environment(tmp_path, monkeypatch):
    path = tmp_path / ".env"
    path.write_text("# comment\nFROM_FILE=file\nALREADY_SET=file\n", encoding="utf-8")
    monkeypatch.setenv("ALREADY_SET", "environment")
    monkeypatch.delenv("FROM_FILE", raising=False)
    load_env_file(path)
    assert os.environ["FROM_FILE"] == "file"
    assert os.environ["ALREADY_SET"] == "environment"
    monkeypatch.delenv("FROM_FILE")


def test_no_fallback_secret_is_written_in_settings_or_compose():
    for name in ("config/settings.py", "docker-compose.yml"):
        if not (ROOT / name).is_file():  # the compose file is not copied into the image
            continue
        text = (ROOT / name).read_text(encoding="utf-8")
        assert "local-development-only" not in text
        assert ":-chabagan" not in text
        assert '"chabagan"' not in text


def test_only_worker_reads_openai_file_settings(tmp_path, monkeypatch):
    path = tmp_path / ".env"
    path.write_text('OPENAI_API_KEY="test-file-key"\nOPENAI_MODEL=test-file-model\nOPENAI_SERVICE_TIER=fast\n',
                    encoding="utf-8-sig")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_MODEL", raising=False)
    monkeypatch.delenv("OPENAI_SERVICE_TIER", raising=False)
    load_env_file(path)
    assert worker_openai_settings(path) == ("test-file-key", "test-file-model", "fast")
    assert "OPENAI_SERVICE_TIER" not in os.environ
    assert "OPENAI_API_KEY" not in os.environ and "OPENAI_MODEL" not in os.environ
    monkeypatch.setenv("OPENAI_API_KEY", "test-env-key")
    monkeypatch.setenv("OPENAI_SERVICE_TIER", "default")
    assert worker_openai_settings(path) == ("test-env-key", "test-file-model", "default")
    monkeypatch.setenv("OPENAI_API_KEY", "")
    monkeypatch.setenv("OPENAI_SERVICE_TIER", "")
    assert worker_openai_settings(path) == ("", "test-file-model", "")


def test_legacy_worker_env_inherits_project_service_tier(tmp_path, monkeypatch):
    path = tmp_path / ".env"
    path.write_text("OPENAI_MODEL=test-file-model\n", encoding="utf-8")
    monkeypatch.setenv("OPENAI_API_KEY", "test-env-key")
    monkeypatch.delenv("OPENAI_MODEL", raising=False)
    monkeypatch.delenv("OPENAI_SERVICE_TIER", raising=False)
    assert worker_openai_settings(path) == ("test-env-key", "test-file-model", "")
