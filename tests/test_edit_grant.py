"""bin/edit-grant.py: the request spec, the never-grantable file, and `list`."""
import json
import time

import pytest

from conftest import PACKAGE_ROOT, import_script


@pytest.fixture
def eg(tmp_path, monkeypatch):
    monkeypatch.setenv("KARAKOS_HOME", str(tmp_path))
    monkeypatch.setenv("KARAKOS_AGENT", "helper")
    mod = import_script("edit-grant", PACKAGE_ROOT / "bin" / "edit-grant.py")
    stub = tmp_path / "ask-stub.py"
    stub.write_text(
        "import sys, shutil, pathlib\n"
        f"shutil.copy(sys.argv[3], {str(tmp_path / 'seen-spec.json')!r})\n"
        "print('ask-stub123')\n")
    monkeypatch.setattr(mod, "ASK_PY", stub)
    monkeypatch.setattr(mod, "ROOT", tmp_path)
    return mod


def test_request_writes_spec(eg, tmp_path, capsys):
    rc = eg.main(["request", "--paths", "config/*", "system/hooks/*.py",
                  "--reason", "tune hooks", "--ttl-min", "30"])
    assert rc == 0
    assert capsys.readouterr().out.strip() == "ask-stub123"
    spec = json.loads((tmp_path / "seen-spec.json").read_text())
    assert spec["kind"] == "edit-grant"
    assert spec["grant"] == {"agent": "helper", "paths": ["config/*", "system/hooks/*.py"],
                             "ttl_min": 30}
    assert [o["label"] for o in spec["options"]] == ["Approve", "Deny"]
    assert spec["recommendation"] == 0
    assert spec["problem"] == ("helper asks to edit protected paths: config/*, system/hooks/*.py. "
                               "Reason: tune hooks. Valid for 30 min after approval.")


def test_default_ttl_is_60(eg, tmp_path):
    assert eg.main(["request", "--paths", "config/*", "--reason", "r"]) == 0
    assert json.loads((tmp_path / "seen-spec.json").read_text())["grant"]["ttl_min"] == 60


@pytest.mark.parametrize("glob", [".karakos/edit-grants.jsonl", ".karakos/*", "*", ".k*/e*"])
def test_glob_covering_grant_file_exits_2(eg, tmp_path, capsys, glob):
    assert eg.main(["request", "--paths", "config/*", glob, "--reason", "r"]) == 2
    assert "never grantable" in capsys.readouterr().err
    assert not (tmp_path / "seen-spec.json").exists()


@pytest.mark.parametrize("ttl", ["0", "1441"])
def test_ttl_bounds_exit_2(eg, ttl):
    assert eg.main(["request", "--paths", "config/*", "--reason", "r", "--ttl-min", ttl]) == 2


def test_no_agent_exits_2(eg, monkeypatch):
    monkeypatch.delenv("KARAKOS_AGENT")
    assert eg.main(["request", "--paths", "config/*", "--reason", "r"]) == 2
    assert eg.main(["list"]) == 2


def test_list_filters_agent_and_expiry(eg, tmp_path, capsys):
    now = time.time()
    rows = [
        {"agent": "helper", "paths": ["config/*"], "ask_id": "ask-live", "expires_at": now + 600},
        {"agent": "helper", "paths": ["system/*"], "ask_id": "ask-old", "expires_at": now - 5},
        {"agent": "other", "paths": ["config/*"], "ask_id": "ask-other", "expires_at": now + 600},
    ]
    (tmp_path / ".karakos").mkdir()
    (tmp_path / ".karakos" / "edit-grants.jsonl").write_text(
        "\n".join(json.dumps(r) for r in rows) + "\nbroken\n")
    assert eg.main(["list"]) == 0
    out = capsys.readouterr().out
    assert "ask-live" in out and "ask-old" not in out and "ask-other" not in out


def test_list_without_file_is_empty(eg, capsys):
    assert eg.main(["list"]) == 0
    assert capsys.readouterr().out == ""


# ---- ask.py keeps the two extra keys ------------------------------------------------

def test_ask_post_persists_kind_and_grant(tmp_path, monkeypatch):
    import importlib.util
    monkeypatch.setenv("KARAKOS_HOME", str(tmp_path))
    monkeypatch.setenv("KARAKOS_AGENT", "helper")
    monkeypatch.setenv("OWNER_DISCORD_ID", "1001")
    spec_ = importlib.util.spec_from_file_location("ask_for_grant", PACKAGE_ROOT / "bin" / "ask.py")
    ask = importlib.util.module_from_spec(spec_)
    spec_.loader.exec_module(ask)
    monkeypatch.setattr(ask, "discord", lambda *a, **k: (200, {"id": "9"}))
    monkeypatch.setattr(ask.time, "sleep", lambda s: None)

    def post(**over):
        spec = {"channel": "123", "title": "t", "options": [{"label": "Approve"}, {"label": "Deny"}],
                "recommendation": 0, "kind": "edit-grant",
                "problem": "helper asks to edit protected paths: config/*. Reason: r. Valid for 5 min after approval.",
                "grant": {"agent": "helper", "paths": ["config/*"], "ttl_min": 5}}
        spec.update(over)
        f = tmp_path / "s.json"
        f.write_text(json.dumps(spec))
        return ask.cmd_post(str(f))

    ask_id = post()
    saved = json.loads((tmp_path / "data" / "asks" / f"{ask_id}.json").read_text())
    assert saved["kind"] == "edit-grant"
    assert saved["grant"] == {"agent": "helper", "paths": ["config/*"], "ttl_min": 5}

    # the grant must be what the owner reads, and must be the asking agent's
    with pytest.raises(ask.AskError):
        post(grant={"agent": "helper", "paths": ["*"], "ttl_min": 5})
    with pytest.raises(ask.AskError):
        post(grant={"agent": "other", "paths": ["config/*"], "ttl_min": 5})
    with pytest.raises(ask.AskError):
        post(grant={"agent": "helper", "paths": ["config/*"], "ttl_min": 5000})


@pytest.mark.parametrize("glob", ["config/x. Reason: z", "a,b", "config/ x"])
def test_glob_with_space_or_comma_exits_2(eg, tmp_path, capsys, glob):
    assert eg.main(["request", "--paths", glob, "--reason", "r"]) == 2
    assert "a glob may hold only" in capsys.readouterr().err
    assert not (tmp_path / "seen-spec.json").exists()
