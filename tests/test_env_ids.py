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
