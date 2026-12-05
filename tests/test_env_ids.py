import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("env_ids", ROOT / "lib" / "env_ids.py")
env_ids = importlib.util.module_from_spec(spec)
spec.loader.exec_module(env_ids)
PATS = env_ids._token_patterns()


def run(text):
    return env_ids.filter_text(text, PATS)


def test_allowed_names_pass():
    kept, dropped = run("# c\nDISCORD_ROLE_ID_MAIN=123\nexport LOG_LEVEL='info'\n"
                        "HEARTBEAT_MINUTES=30\nMAIN_GUILD_ID=9\n")
    assert kept == ["DISCORD_ROLE_ID_MAIN=123", "LOG_LEVEL=info", "HEARTBEAT_MINUTES=30", "MAIN_GUILD_ID=9"]
    assert dropped == []


def test_secret_names_and_unlisted_names_refused():
    kept, dropped = run("DISCORD_ROLE_ID_TOKEN=1\nHEARTBEAT_KEY=1\nGITHUB_TOKEN=x\n"
                        "PATH=/bin\nMAIN_CHANNEL_ID=5\nnot a line\n")
    assert kept == []
    assert len(dropped) == 6


def test_token_shaped_and_unplain_values_refused():
    tok = "gh" + "p_" + "A" * 36
    kept, dropped = run(f"LOG_LEVEL={tok}\nLOG_LEVEL=a b\nLOG_LEVEL=$(id)\nLOG_LEVEL=ok\n")
    assert kept == ["LOG_LEVEL=ok"] and len(dropped) == 3


def test_cli_writes_filtered_file_and_never_echoes_values(tmp_path, capsys):
    src, out = tmp_path / "ids", tmp_path / "out"
    src.write_text("DISCORD_ROLE_ID_X=7\nAPI_KEY=hunter2\n")
    assert env_ids.main(["--src", str(src), "--out", str(out)]) == 0
    assert out.read_text() == "DISCORD_ROLE_ID_X=7\n"
    assert "hunter2" not in capsys.readouterr().err
    src.unlink()
    env_ids.main(["--src", str(src), "--out", str(out)])
    assert not out.exists()


def test_ids_file_is_not_caught_by_the_env_deny_rules():
    """The agent edits this file under a grant, so the .env deny rules must not match it."""
    import fnmatch
    import json
    import re
    deny = json.loads((ROOT / "config" / "claude-settings.json").read_text())["permissions"]["deny"]
    pats = [d[d.index("(") + 1:-1] for d in deny if d.startswith(("Read(", "Edit("))]
    for name in ("config/agent-ids.conf", "config/agent-ids.filtered"):
        assert not any(fnmatch.fnmatch(name, p.replace("**/", "*")) for p in pats), name
        assert not re.match(r"^\.env(?:\.[\w.-]+)?$", name.rsplit("/", 1)[1]), name


def test_clash_with_env_file_warns_by_name_and_never_prints_a_value(tmp_path, capsys):
    src, out, envf = tmp_path / "ids", tmp_path / "out", tmp_path / "env"
    src.write_text("DISCORD_ROLE_ID_X=7\nLOG_LEVEL=info\n")
    envf.write_text("# c\nexport DISCORD_ROLE_ID_X=999888777\nOTHER=1\n")
    assert env_ids.main(["--src", str(src), "--out", str(out), "--env", str(envf)]) == 0
    err = capsys.readouterr().err
    assert "DISCORD_ROLE_ID_X is also set in env" in err and "LOG_LEVEL" not in err
    assert "999888777" not in err
    assert out.read_text() == "DISCORD_ROLE_ID_X=7\nLOG_LEVEL=info\n"
    # no env file, no complaint
    env_ids.main(["--src", str(src), "--out", str(out), "--env", str(tmp_path / "none")])
    assert capsys.readouterr().err == ""
