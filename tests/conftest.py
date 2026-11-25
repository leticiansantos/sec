"""Shared pytest fixtures. Synthetic data only (see docs/CONTRACTS.md §8)."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SEC_PY = REPO_ROOT / "skill" / "scripts" / "sec.py"
FIXTURES = REPO_ROOT / "tests" / "fixtures"

GIT_ENV = {
    "GIT_AUTHOR_NAME": "Sec Test",
    "GIT_AUTHOR_EMAIL": "sec-test@example.com",
    "GIT_COMMITTER_NAME": "Sec Test",
    "GIT_COMMITTER_EMAIL": "sec-test@example.com",
    "GIT_CONFIG_NOSYSTEM": "1",
}


def _no_data_dir(tmp_path_factory) -> str:
    """A path that never exists: SEC_DATA_DIR points here so a test cannot resolve a real folder."""
    return str(tmp_path_factory.getbasetemp() / "no-data-dir")


@pytest.fixture(scope="session", autouse=True)
def real_data_folder_is_unreachable(tmp_path_factory):
    """Fail the whole run if the isolation below could still resolve a folder outside the tmp base.

    Runs with the same environment ``isolated_env`` builds, never with the real HOME.
    """
    from seclib import SecError, config

    base = tmp_path_factory.getbasetemp().resolve()
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("HOME", str(tmp_path_factory.mktemp("guard-home")))
        mp.setenv("SEC_DATA_DIR", _no_data_dir(tmp_path_factory))
        for key in ("CLAUDE_PROJECT_DIR", "XDG_CONFIG_HOME"):
            mp.delenv(key, raising=False)
        try:
            path, source = config.resolve_data_dir(None)
        except SecError as err:
            assert err.code == "data-dir-not-found", err.code
        else:
            assert base in path.parents, f"the test isolation resolves {path} (via {source}), outside {base}"
    yield


@pytest.fixture(autouse=True)
def isolated_env(tmp_path_factory, monkeypatch):
    """Keep every test away from the real machine state.

    HOME points to an empty tmp dir (so ``~/.config/sec/path`` and the
    user's global git config are never read), SEC_DATA_DIR points to a path that
    does not exist and the other data-folder variables are unset. Tests that need them set them explicitly.
    """
    home = tmp_path_factory.mktemp("home")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("SEC_DATA_DIR", _no_data_dir(tmp_path_factory))   # never exists: resolves nothing
    monkeypatch.delenv("CLAUDE_PROJECT_DIR", raising=False)
    monkeypatch.delenv("SEC_ALLOW_PUSH", raising=False)
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    for key, value in GIT_ENV.items():
        monkeypatch.setenv(key, value)
    return home


@pytest.fixture
def fixtures_dir() -> Path:
    """``tests/fixtures`` (read-only: copy before writing)."""
    return FIXTURES


@pytest.fixture
def data_dir(tmp_path) -> Path:
    """A writable copy of the synthetic v2 data folder ``tests/fixtures/data`` (sec.toml + sec.sql).

    ``sec.db`` is built from ``sec.sql`` on first use (CONTRACTS §4.3).
    """
    target = tmp_path / "data"
    shutil.copytree(FIXTURES / "data", target)
    return target


@pytest.fixture
def md_data_dir(tmp_path) -> Path:
    """A writable copy of the v1 (schema 1, Markdown) folder ``tests/fixtures/md-v1``."""
    target = tmp_path / "md-data"
    shutil.copytree(FIXTURES / "md-v1", target)
    return target


def _git(repo: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, text=True, check=check
    )


class GitRepo:
    """Small helper around a throwaway git repo."""

    def __init__(self, path: Path):
        self.path = path

    def git(self, *args: str, check: bool = True) -> subprocess.CompletedProcess:
        return _git(self.path, *args, check=check)

    def write(self, rel: str, content: str) -> Path:
        target = self.path / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        return target

    def commit_all(self, message: str) -> str:
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", message)
        return self.head()

    def head(self) -> str:
        return self.git("rev-parse", "HEAD").stdout.strip()

    def log_subjects(self) -> list[str]:
        out = self.git("log", "--format=%s", check=False).stdout
        return [line for line in out.splitlines() if line]


@pytest.fixture
def make_git_repo(tmp_path):
    """Factory: ``make_git_repo(path=None, initial_commit=True) -> GitRepo``.

    Without ``path`` a new dir under tmp_path is used; with an existing dir
    (e.g. ``data_dir``) that dir becomes the repo.
    """
    counter = {"n": 0}

    def factory(path: Path | None = None, initial_commit: bool = True) -> GitRepo:
        if path is None:
            counter["n"] += 1
            path = tmp_path / f"repo{counter['n']}"
        path.mkdir(parents=True, exist_ok=True)
        _git(path, "init", "-q", "-b", "main")
        repo = GitRepo(path)
        if initial_commit:
            repo.commit_all("initial")
        return repo

    return factory


@pytest.fixture
def run_sec():
    """Run ``sec.py`` as a subprocess: ``run_sec(*args, env=None, cwd=None, input=None)``.

    Returns the CompletedProcess (text mode). The autouse ``isolated_env``
    already applies, so pass ``env={"SEC_DATA_DIR": ...}`` or ``--data``.
    """

    def runner(*args: str, env: dict[str, str] | None = None, cwd: Path | None = None,
               input: str | None = None) -> subprocess.CompletedProcess:
        full_env = dict(os.environ)
        if env:
            full_env.update(env)
        return subprocess.run(
            [sys.executable, str(SEC_PY), *args],
            capture_output=True, text=True, env=full_env, cwd=cwd, input=input,
        )

    return runner
