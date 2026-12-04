"""A button press on a non-blocking ask always gets an answer from the relay.

Discord shows "application didn't respond" when an interaction is never
acknowledged; a press from a non-owner used to end that way.
"""
import asyncio
import importlib.util
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("discord", reason="relay.py imports discord.py")

RELAY_PATH = Path(__file__).parent.parent / "bin" / "relay.py"


@pytest.fixture
def relay(tmp_path):
    ws = tmp_path / "ws"
    (ws / "logs").mkdir(parents=True)
    (ws / "bin").mkdir()
    prev = os.environ.get("WORKSPACE_ROOT")
    os.environ["WORKSPACE_ROOT"] = str(ws)
    try:
        spec = importlib.util.spec_from_file_location("relay_ask_press_under_test", RELAY_PATH)
        mod = importlib.util.module_from_spec(spec)
        sys.modules["relay_ask_press_under_test"] = mod
        spec.loader.exec_module(mod)
    finally:
        if prev is None:
            os.environ.pop("WORKSPACE_ROOT", None)
        else:
            os.environ["WORKSPACE_ROOT"] = prev
    mod._ws = ws
    return mod


def _press(relay, outcome, exit_code=0):
    (relay._ws / "bin" / "ask.py").write_text(
        f"import sys\nprint({outcome!r})\nsys.exit({exit_code})\n")
    cls = next(v for v in vars(relay).values()
               if isinstance(v, type) and hasattr(v, "_route_ask2"))
    calls = []

    class Resp:
        async def defer(self):
            calls.append(("defer", None))

        async def send_message(self, text, ephemeral=False):
            calls.append(("send", ephemeral))

    me = SimpleNamespace()
    me._ask2_note = lambda i, n: cls._ask2_note(me, i, n)
    interaction = SimpleNamespace(user=SimpleNamespace(id=5), response=Resp())
    assert asyncio.run(cls._route_ask2(me, interaction, "kask2:ask-x:0")) is True
    return calls


def test_owner_press_is_deferred(relay):
    assert _press(relay, "answered") == [("defer", None)]


def test_non_owner_press_gets_an_ephemeral_note(relay):
    assert _press(relay, "ignored") == [("send", True)]


def test_unrelated_custom_id_is_not_ours(relay):
    cls = next(v for v in vars(relay).values()
               if isinstance(v, type) and hasattr(v, "_route_ask2"))
    assert asyncio.run(cls._route_ask2(SimpleNamespace(), SimpleNamespace(), "other:1:2")) is False


# ---- edit-grant asks: the relay records an approved press ---------------------------

QUESTION = ("helper asks to edit protected paths: config/*. Reason: r. "
            "Valid for 10 min after approval.")


def _grant_ask(relay, kind="edit-grant", asked_by="helper"):
    import json
    d = relay._ws / "data" / "asks"
    d.mkdir(parents=True, exist_ok=True)
    (d / "ask-x.json").write_text(json.dumps({
        "id": "ask-x", "kind": kind, "asked_by": asked_by,
        "grant": {"agent": "helper", "paths": ["config/*"], "ttl_min": 10}}))
    return relay._ws / ".karakos" / "edit-grants.jsonl"


def _press_idx(relay, outcome, idx, shown=QUESTION):
    cls = next(v for v in vars(relay).values()
               if isinstance(v, type) and hasattr(v, "_route_ask2"))
    (relay._ws / "bin" / "ask.py").write_text(f"print({outcome!r})\n")

    class Resp:
        async def defer(self):
            pass

        async def send_message(self, text, ephemeral=False):
            pass

    me = SimpleNamespace()
    me._ask2_note = lambda i, n: cls._ask2_note(me, i, n)
    message = SimpleNamespace(embeds=[SimpleNamespace(description=shown)])
    interaction = SimpleNamespace(user=SimpleNamespace(id=1001), response=Resp(), message=message)
    asyncio.run(cls._route_ask2(me, interaction, f"kask2:ask-x:{idx}"))


def test_relay_ask_edit_grant_approve_press_appends_one_grant(relay):
    import json
    import stat
    import time
    f = _grant_ask(relay)
    _press_idx(relay, "answered", 0)
    (line,) = f.read_text().splitlines()
    g = json.loads(line)
    assert (g["agent"], g["paths"], g["approved_by"], g["ask_id"]) == \
        ("helper", ["config/*"], "1001", "ask-x")
    assert g["expires_at"] == g["granted_at"] + 600
    assert abs(g["granted_at"] - time.time()) < 30
    assert stat.S_IMODE(f.stat().st_mode) == 0o600


@pytest.mark.parametrize("outcome,idx", [("answered", 1), ("ignored", 0), ("already", 0),
                                         ("closed", 0)])
def test_relay_ask_edit_grant_other_presses_append_nothing(relay, outcome, idx):
    f = _grant_ask(relay)
    _press_idx(relay, outcome, idx)
    assert not f.exists()


def test_relay_ask_edit_grant_plain_ask_appends_nothing(relay):
    f = _grant_ask(relay, kind="question")
    _press_idx(relay, "answered", 0)
    assert not f.exists()


@pytest.mark.parametrize("shown", ["Lunch?", "", QUESTION.replace("config/*", "system/*"),
                                   QUESTION.replace("10 min", "1440 min")])
def test_relay_ask_edit_grant_rewritten_ask_file_appends_nothing(relay, shown):
    """The ask file is agent-writable: the grant must match the message the owner pressed."""
    f = _grant_ask(relay)
    _press_idx(relay, "answered", 0, shown=shown)
    assert not f.exists()


def test_relay_ask_edit_grant_out_of_range_ttl_appends_nothing(relay):
    import json
    f = _grant_ask(relay)
    ask = relay._ws / "data" / "asks" / "ask-x.json"
    d = json.loads(ask.read_text())
    d["grant"]["ttl_min"] = 99999
    ask.write_text(json.dumps(d))
    _press_idx(relay, "answered", 0, shown=QUESTION.replace("10 min", "99999 min"))
    assert not f.exists()


def test_relay_ask_edit_grant_shard_id_differs_from_agent(relay):
    f = _grant_ask(relay, asked_by="helper-2")
    _press_idx(relay, "answered", 0)
    assert len(f.read_text().splitlines()) == 1


def test_relay_ask_edit_grant_missing_ask_file_is_swallowed(relay):
    _press_idx(relay, "answered", 0)      # no data/asks/ask-x.json: logged, no raise


def test_relay_ask_edit_grant_globs_cannot_borrow_from_the_reason(relay):
    """An agent-chosen reason "z, *" must not let a rewritten ask file grant "*"."""
    import json
    f = _grant_ask(relay)
    ask = relay._ws / "data" / "asks" / "ask-x.json"
    d = json.loads(ask.read_text())
    d["grant"]["paths"] = ["config/x. Reason: z", "*"]
    ask.write_text(json.dumps(d))
    shown = ("helper asks to edit protected paths: config/x. Reason: z, *. "
             "Valid for 10 min after approval.")
    _press_idx(relay, "answered", 0, shown=shown)
    assert not f.exists()


def test_relay_ask_edit_grant_ttl_cannot_come_from_the_reason(relay):
    import json
    f = _grant_ask(relay)
    ask = relay._ws / "data" / "asks" / "ask-x.json"
    d = json.loads(ask.read_text())
    d["grant"]["ttl_min"] = 1440
    ask.write_text(json.dumps(d))
    shown = ("helper asks to edit protected paths: config/*. Reason: Valid for 1440 min. "
             "Valid for 10 min after approval.")
    _press_idx(relay, "answered", 0, shown=shown)
    assert not f.exists()
