"""The plain-prose procedure skill validates, and its checker runs when spaCy is present."""
import json
import os
import subprocess
import sys

import pytest

from conftest import PACKAGE_ROOT
from lib import procedure_skills as ps

SKILLS = PACKAGE_ROOT / "skills"
CHECK = SKILLS / "plain-prose" / "check.py"


def test_plain_prose_validates_as_procedure_skill():
    result = ps.validate(SKILLS, "plain-prose")
    assert result["ok"] and result["kind"] == "procedure", result["problems"]


def test_checker_exists_and_is_executable():
    assert CHECK.exists()
    assert os.access(CHECK, os.X_OK)


def test_checker_flags_dropped_that():
    spacy = pytest.importorskip("spacy")
    if not spacy.util.is_package("en_core_web_sm"):
        pytest.skip("en_core_web_sm model not installed")
    proc = subprocess.run(
        [sys.executable, str(CHECK), "--json"],
        input="This is the list you showed me.\n",
        capture_output=True, text=True, timeout=120,
    )
    assert proc.returncode == 0, proc.stderr
    rules = [f["rule"] for f in json.loads(proc.stdout)["findings"]]
    assert "dropped-that" in rules
