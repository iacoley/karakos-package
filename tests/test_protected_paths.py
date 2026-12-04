"""
Tests for system/check-protected-paths.py — Git pre-commit protection.
"""

import json
import os
from pathlib import Path

import pytest

from conftest import import_script, PACKAGE_ROOT


class TestTier1Protection:
    """Verify Tier 1 paths are blocked from commit."""

    def _make_checker(self, tmp_workspace, protected_paths_config, monkeypatch):
        monkeypatch.setenv("WORKSPACE_ROOT", str(tmp_workspace))
        return import_script("check-protected-paths")

    def test_blocks_system_directory(self, tmp_workspace, protected_paths_config, monkeypatch):
        cpp = self._make_checker(tmp_workspace, protected_paths_config, monkeypatch)
        assert cpp.check_tier1("system/some-file.py", protected_paths_config["tier1_protected"])

    def test_blocks_config_directory(self, tmp_workspace, protected_paths_config, monkeypatch):
        cpp = self._make_checker(tmp_workspace, protected_paths_config, monkeypatch)
        assert cpp.check_tier1("config/agents.json", protected_paths_config["tier1_protected"])

    def test_blocks_specific_files(self, tmp_workspace, protected_paths_config, monkeypatch):
        cpp = self._make_checker(tmp_workspace, protected_paths_config, monkeypatch)
        assert cpp.check_tier1("bin/agent-server.py", protected_paths_config["tier1_protected"])
        assert cpp.check_tier1("bin/relay.py", protected_paths_config["tier1_protected"])
        assert cpp.check_tier1("Dockerfile", protected_paths_config["tier1_protected"])

    def test_allows_non_protected_files(self, tmp_workspace, protected_paths_config, monkeypatch):
        cpp = self._make_checker(tmp_workspace, protected_paths_config, monkeypatch)
        assert not cpp.check_tier1("README.md", protected_paths_config["tier1_protected"])
        assert not cpp.check_tier1("docs/QUICKSTART.md", protected_paths_config["tier1_protected"])


class TestTier2ReviewRequired:
    """Verify Tier 2 paths are flagged for review."""

    def _make_checker(self, tmp_workspace, protected_paths_config, monkeypatch):
        monkeypatch.setenv("WORKSPACE_ROOT", str(tmp_workspace))
        return import_script("check-protected-paths")

    def test_flags_bin_directory(self, tmp_workspace, protected_paths_config, monkeypatch):
        cpp = self._make_checker(tmp_workspace, protected_paths_config, monkeypatch)
        assert cpp.check_tier2("bin/heartbeat.sh", protected_paths_config["tier2_review_required"])

    def test_flags_agent_templates(self, tmp_workspace, protected_paths_config, monkeypatch):
        cpp = self._make_checker(tmp_workspace, protected_paths_config, monkeypatch)
        assert cpp.check_tier2("agents/templates/primary.md", protected_paths_config["tier2_review_required"])

    def test_allows_unprotected_paths(self, tmp_workspace, protected_paths_config, monkeypatch):
        cpp = self._make_checker(tmp_workspace, protected_paths_config, monkeypatch)
        assert not cpp.check_tier2("README.md", protected_paths_config["tier2_review_required"])


class TestOverrides:
    """Verify unprotected overrides bypass protection."""

    def _make_checker(self, tmp_workspace, protected_paths_config, monkeypatch):
        monkeypatch.setenv("WORKSPACE_ROOT", str(tmp_workspace))
        return import_script("check-protected-paths")

    def test_persona_files_are_unprotected(self, tmp_workspace, protected_paths_config, monkeypatch):
        cpp = self._make_checker(tmp_workspace, protected_paths_config, monkeypatch)
        overrides = protected_paths_config["unprotected_overrides"]
        assert cpp.is_override("agents/test-agent/persona/voice.md", overrides)

    def test_journal_files_are_unprotected(self, tmp_workspace, protected_paths_config, monkeypatch):
        cpp = self._make_checker(tmp_workspace, protected_paths_config, monkeypatch)
        overrides = protected_paths_config["unprotected_overrides"]
        assert cpp.is_override("agents/test-agent/journal/2026-04-10.md", overrides)

    def test_non_override_paths_are_not_bypassed(self, tmp_workspace, protected_paths_config, monkeypatch):
        cpp = self._make_checker(tmp_workspace, protected_paths_config, monkeypatch)
        overrides = protected_paths_config["unprotected_overrides"]
        assert not cpp.is_override("bin/agent-server.py", overrides)
        assert not cpp.is_override("config/agents.json", overrides)


class TestEditGrants:
    """A staged tier 1 path passes only with an active grant for $KARAKOS_AGENT."""

    @pytest.fixture
    def repo(self, tmp_path, monkeypatch):
        import subprocess
        import shutil
        (tmp_path / "config").mkdir()
        shutil.copy(PACKAGE_ROOT / "config" / "protected-paths.json", tmp_path / "config")
        (tmp_path / "config" / "hooks.json").write_text("{}")
        for cmd in (["init", "-q"], ["add", "config/hooks.json"]):
            subprocess.run(["git", *cmd], cwd=tmp_path, check=True, capture_output=True)
        monkeypatch.setenv("WORKSPACE_ROOT", str(tmp_path))
        monkeypatch.delenv("KARAKOS_HOME", raising=False)
        monkeypatch.delenv("KARAKOS_AGENT", raising=False)
        return tmp_path

    def _run(self, repo, agent=None):
        import subprocess
        import sys
        env = {k: v for k, v in os.environ.items() if k != "KARAKOS_AGENT"}
        env["WORKSPACE_ROOT"] = str(repo)
        if agent:
            env["KARAKOS_AGENT"] = agent
        return subprocess.run([sys.executable, str(PACKAGE_ROOT / "system" / "check-protected-paths.py"),
                               "--staged"], capture_output=True, text=True, env=env, cwd=repo)

    def _grant(self, repo, agent="helper", expires_at=None):
        import time
        (repo / ".karakos").mkdir(exist_ok=True)
        (repo / ".karakos" / "edit-grants.jsonl").write_text(json.dumps({
            "agent": agent, "paths": ["config/*"], "ask_id": "ask-xyz",
            "expires_at": expires_at or time.time() + 600}) + "\n")

    def test_fails_without_grant(self, repo):
        r = self._run(repo, "helper")
        assert r.returncode == 1 and "BLOCKED" in r.stdout

    def test_passes_with_active_grant(self, repo):
        self._grant(repo)
        r = self._run(repo, "helper")
        assert r.returncode == 0, r.stdout
        assert "granted by ask-xyz" in r.stdout

    def test_other_agent_or_expired_still_fails(self, repo):
        self._grant(repo, agent="other")
        assert self._run(repo, "helper").returncode == 1
        self._grant(repo, expires_at=1)
        assert self._run(repo, "helper").returncode == 1

    def test_operator_commit_unchanged(self, repo):
        self._grant(repo)
        assert self._run(repo, None).returncode == 1

    def test_active_grant_function(self, repo):
        cpp = import_script("check-protected-paths")
        self._grant(repo)
        assert cpp.active_grant("helper", "config/x.json", root=repo)["ask_id"] == "ask-xyz"
        assert cpp.active_grant("helper", "config/x.json", now=4e9, root=repo) is None
        assert cpp.active_grant("helper", ".karakos/edit-grants.jsonl", root=repo) is None
        assert cpp.active_grant("helper", "config/x.json", root=repo / "nowhere") is None
