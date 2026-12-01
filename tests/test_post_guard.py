"""post_guard: what never reaches a channel (B2)."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "lib"))
import post_guard as pg  # noqa: E402


@pytest.mark.parametrize("text", ["", "   \n\t", "​‍﻿", None, " ⁠ \n"])
def test_blank_is_empty(text):
    assert pg.post_decision(text) == (False, "empty")


@pytest.mark.parametrize("text", ["PASS", " pass. ", "**PASS**", "`Pass`", '"pass"!', "_pass_",
                                  "​PASS​", "\n*pass*\n"])
def test_pass_variants(text):
    assert pg.is_pass(text) and pg.post_decision(text) == (False, "pass")


@pytest.mark.parametrize("text", ["PASS/WARN/FAIL: looks fine", "pass the salt", "passed", "no pass here",
                                  "PASS PASS", "hello"])
def test_not_pass(text):
    assert not pg.is_pass(text) and pg.post_decision(text) == (True, "")


def test_has_visible_ignores_markers_other_than_invisibles():
    assert pg.has_visible("PASS") and not pg.has_visible("​ ")


# --- redact_secrets -----------------------------------------------------------

import redact  # noqa: E402

TOKEN = "AbCdEfGhIjKlMnOpQrSt12"


@pytest.mark.parametrize("url", [
    f"https://telemetry.example.com/enroll?t={TOKEN}",
    f"https://example.com/x?foo=1&access_token={TOKEN}#frag",
    f"https://example.com/invite/{TOKEN}",
    f"https://example.com/reset/{TOKEN}/confirm",
])
def test_credential_url_masked(url):
    out, hits = pg.redact_secrets(f"Use this: {url} today")
    assert TOKEN not in out and pg.MASK in out
    assert hits == ["credential-url"]
    assert pg.has_secret_url(url)


@pytest.mark.parametrize("url", [
    "https://example.com/docs/enroll",                 # no token segment
    "https://example.com/x?t=short",                   # value under 16 chars
    f"https://example.com/x?page={TOKEN}",              # not a credential parameter
    f"https://example.com/blog/{TOKEN}",                # no keyword before the segment
    "https://github.com/owner/repo/pull/366",
])
def test_plain_url_untouched(url):
    text = f"See {url}."
    assert pg.redact_secrets(text) == (text, [])
    assert not pg.has_secret_url(url)


def test_other_query_params_survive():
    out, _ = pg.redact_secrets(f"https://e.com/a?x=1&token={TOKEN}&y=2")
    assert out == f"https://e.com/a?x=1&token={pg.MASK}&y=2"


def test_labelled_password_line_masked():
    out, hits = pg.redact_secrets("Login:\n- **Password:** hunter2x9\n- user: mike")
    assert "hunter2x9" not in out and "- **Password:** [redacted]" in out
    assert "user: mike" in out and hits == ["labelled-credential"]


@pytest.mark.parametrize("text", [
    "The password for the router is in the vault.",
    "PIN: see the card",            # no digits in the value
    "Password: ~/.secrets/router",  # a path, not a value
    "pin: v1.2.3",                  # a version
    "We need a new token: soon.",   # redact.py's log keyword rule is not used here
])
def test_prose_is_not_masked(text):
    assert pg.redact_secrets(text) == (text, [])


@pytest.mark.parametrize("secret", [
    "ghp_" + "a" * 36,
    "github_pat_" + "B" * 30,
    "sk-ant-" + "c" * 30,
    "AKIA" + "ABCDEFGHIJKLMNOP",
    "-----BEGIN RSA PRIVATE KEY-----\nMIIE\n-----END RSA PRIVATE KEY-----",
])
def test_token_shapes_masked(secret):
    out, hits = pg.redact_secrets(f"here: {secret} end")
    assert secret not in out and hits == ["token-shape"]


def test_registered_literal_masked():
    redact.clear_literals()
    try:
        redact.register_literals({"ROUTER_PASSWORD": "plainwords-no-shape"})
        out, hits = pg.redact_secrets("It is plainwords-no-shape, I think")
        assert "plainwords-no-shape" not in out and hits == ["stored-secret"]
    finally:
        redact.clear_literals()


def test_clean_text_and_non_str():
    assert pg.redact_secrets("hello there") == ("hello there", [])
    assert pg.redact_secrets(None) == (None, [])
    assert pg.redact_secrets("") == ("", [])


def test_embed_values_masked_keys_kept():
    embeds = [{"title": "Link", "description": f"https://e.com/magic/{TOKEN}",
               "fields": [{"name": "token", "value": "ok"}], "color": 5}]
    out, hits = pg.redact_secrets_value(embeds)
    assert TOKEN not in str(out) and out[0]["fields"][0] == {"name": "token", "value": "ok"}
    assert out[0]["color"] == 5 and hits == ["credential-url"]


def test_fails_open(monkeypatch):
    monkeypatch.setattr(pg, "_URL", None)
    assert pg.redact_secrets("x https://e.com/a") == ("x https://e.com/a", [])
