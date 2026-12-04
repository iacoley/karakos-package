#!/usr/bin/env python3
"""Check prose for four grammar habits that make model text hard to read.

Source: Clark, Martin and Mahowald (2026), "Why is AI-generated language so hard
to understand?", arXiv 2610.29162. Standalone: no imports from the rest of the
package, no paths on disk. Needs spaCy and the en_core_web_sm model.

Usage: check.py [FILE] [--json] [--strict]
  FILE defaults to stdin; "-" is stdin too.
  Default output: one line per finding, "L<line> <rule>: <text>", then
  "N findings in M sentences".
  --json    {"findings": [...], "sentences": M}
  --strict  exit 1 when there is at least one finding (default exit 0)
  exit 2    spaCy or the model is not installed (setup line on stderr)

Rules:
  dropped-that     relative clause with a subject and no relativizer ("the list you showed")
  noun-stack       three or more nouns chained by compounds, at least two of them NOUN
  noun-as-verb     a denominal verb used as a verb ("footnote it")
  inanimate-actor  an inanimate noun subject of an agent verb ("the asymmetry bites")

Not checked: rare word pairings (needs a reference corpus).
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

SETUP = ("check.py: spaCy and en_core_web_sm are needed. One-time setup: "
         "pip install spacy && python -m spacy download en_core_web_sm")

DENOMINAL_VERBS = frozenset({"calendar", "footnote", "showcase", "action", "task", "gift",
    "impact", "dialogue", "bucket", "scope", "ticket", "workshop", "greenlight", "leverage",
    "architect", "journal", "surface", "spotlight", "foreground", "backstop", "sunset", "ladder"})
AGENT_VERBS = frozenset({"bite", "swallow", "eat", "chew", "hide", "want", "know", "think",
    "decide", "refuse", "insist", "complain", "argue", "admit", "fight", "demand", "hunt",
    "bleed", "breathe", "whisper", "scream", "sneak", "punish", "forgive", "believe", "hope",
    "fear", "hate", "love", "crave", "starve"})
ANIMATE_NOUNS = frozenset({"person", "people", "user", "man", "woman", "child", "kid", "team",
    "agent", "principal", "reader", "driver", "doctor", "teacher", "staff", "friend",
    "customer", "owner", "family", "student", "player", "cat", "dog", "bird", "animal",
    "parent", "mother", "father", "wife", "husband", "boy", "girl", "baby", "author", "writer"})

_RELATIVIZER_TAGS = frozenset({"WDT", "WP", "WP$", "WRB"})
_RELATIVIZER_WORDS = frozenset({"that", "which", "who", "whom", "whose"})
_SUBJECT_DEPS = frozenset({"nsubj", "nsubjpass"})
_NOT_ANIMATE_ENTS = frozenset({"PERSON", "ORG", "NORP"})

_FENCE = re.compile(r"```.*?```", re.S)
_INLINE = re.compile(r"`[^`]*`")
_URL = re.compile(r"https?://\S+")

_NLP = None


def strip_code(text: str) -> str:
    """Blank fenced code, inline code spans and URLs with spaces; newlines are kept,
    so line numbers and character offsets stay the same as in the input."""
    def blank(m: re.Match) -> str:
        return re.sub(r"[^\n]", " ", m.group(0))
    for pattern in (_FENCE, _INLINE, _URL):
        text = pattern.sub(blank, text)
    return text


def _nlp():
    global _NLP
    if _NLP is None:
        import spacy
        _NLP = spacy.load("en_core_web_sm")
    return _NLP


def _is_relativizer(tok) -> bool:
    return tok.tag_ in _RELATIVIZER_TAGS or tok.text.lower() in _RELATIVIZER_WORDS


def _compound_group(tok) -> list:
    """tok plus every descendant reached only through compound children."""
    group = [tok]
    for child in tok.children:
        if child.dep_ == "compound":
            group.extend(_compound_group(child))
    return group


def analyze(text: str) -> tuple[list[dict], int]:
    """(findings, number of sentences spaCy found) for text. Runs strip_code first."""
    clean = strip_code(text)
    doc = _nlp()(clean)
    found: list[dict] = []

    for tok in doc:
        # 1. dropped-that
        if tok.dep_ == "relcl":
            has_subj = any(c.dep_ in _SUBJECT_DEPS for c in tok.children)
            has_rel = any(_is_relativizer(c) for c in tok.children)
            if has_subj and not has_rel:
                span = doc[tok.head.i: tok.right_edge.i + 1]
                found.append(_make("dropped-that", tok.sent.text, span.text, span.start_char))

        # 2. noun-stack
        if tok.pos_ in ("NOUN", "PROPN") and tok.dep_ != "compound":
            group = _compound_group(tok)
            nouns = sum(1 for t in group if t.pos_ == "NOUN")
            if len(group) >= 3 and nouns >= 2:
                lo = min(t.i for t in group)
                hi = max(t.i for t in group)
                span = doc[lo: hi + 1]
                found.append(_make("noun-stack", tok.sent.text, span.text, span.start_char))

        # 3. noun-as-verb
        if tok.pos_ == "VERB" and tok.lemma_.lower() in DENOMINAL_VERBS:
            found.append(_make("noun-as-verb", tok.sent.text, tok.text, tok.idx))

        # 4. inanimate-actor
        if tok.dep_ == "nsubj" and tok.head.lemma_.lower() in AGENT_VERBS:
            subj = tok
            if (subj.pos_ == "NOUN" and subj.ent_type_ not in _NOT_ANIMATE_ENTS
                    and subj.lemma_.lower() not in ANIMATE_NOUNS):
                found.append(_make("inanimate-actor", tok.sent.text,
                                   subj.text + " " + tok.head.text, subj.idx))

    found.sort(key=lambda f: f["_offset"])
    for f in found:
        f["line"] = clean[:f["_offset"]].count("\n") + 1
    out = [{"rule": f["rule"], "line": f["line"], "text": f["text"], "sentence": f["sentence"]}
           for f in found]
    return out, len(list(doc.sents))


def _make(rule: str, sent_text: str, text_out: str, offset: int) -> dict:
    return {"rule": rule, "_offset": offset, "text": text_out, "sentence": sent_text.strip()}


def check(text: str) -> list[dict]:
    """Findings for text, ordered by line then character offset. Each is a dict with
    keys rule, line (1-based), text (the flagged span) and sentence (stripped)."""
    return analyze(text)[0]


def main() -> int:
    try:
        import spacy  # noqa: F401
        _nlp()
    except (ImportError, OSError):
        print(SETUP, file=sys.stderr)
        return 2

    ap = argparse.ArgumentParser(description="Flag grammar habits in prose.")
    ap.add_argument("file", nargs="?", default="-", help="file to check (default: stdin)")
    ap.add_argument("--json", action="store_true", help="print JSON")
    ap.add_argument("--strict", action="store_true", help="exit 1 when there are findings")
    args = ap.parse_args()

    if args.file == "-":
        text = sys.stdin.read()
    else:
        text = Path(args.file).read_text(encoding="utf-8")

    findings, sentences = analyze(text)
    if args.json:
        print(json.dumps({"findings": findings, "sentences": sentences}, ensure_ascii=False))
    else:
        for f in findings:
            print(f"L{f['line']} {f['rule']}: {f['text']}")
        print(f"{len(findings)} findings in {sentences} sentences")
    return 1 if (args.strict and findings) else 0


if __name__ == "__main__":
    sys.exit(main())
