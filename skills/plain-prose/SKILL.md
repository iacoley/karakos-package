---
name: plain-prose
description: Write prose without the compressed grammar that makes model text hard to read, and check a draft for it. Use when writing replies, docs or posts, or when asked to make writing plainer.
---

Clark, Martin and Mahowald, "Why is AI-generated language so hard to understand?" (2026, arXiv 2610.29162),
found that model prose overuses a few grammar habits that are linked to slower, harder reading.
Each habit saves a word or two and makes the reader rebuild the missing link. The fix is to
write the link out. Use this when you draft or revise text for a person to read.

## Rules

- **Keep "that" or "which" in relative clauses.** Bad: "the list you showed me". Good: "the list that you showed me".
- **Never stack three or more nouns.** Bad: "the expense claim instructions". Good: "the instructions for the expense claim".
- **Never use a noun as a verb.** Bad: "footnote it". Good: "add a footnote".
- **Give an action verb a subject that can act.** Bad: "this asymmetry bites". Good: "this asymmetry causes trouble".
- **Prefer the common word pairing over a rare one.** Bad: "proffer a rationale". Good: "give a reason".

Split a long sentence rather than compress it to meet a length cap.

## Check a draft

```bash
python3 skills/plain-prose/check.py FILE        # or: some-command | python3 skills/plain-prose/check.py
python3 skills/plain-prose/check.py FILE --json # {"findings": [...], "sentences": N}
python3 skills/plain-prose/check.py FILE --strict  # exit 1 when there is any finding
```

Output is one line per finding, `L<line> <rule>: <text>`, then a count. The rules:

- `dropped-that`: a relative clause with its own subject and no "that", "which" or "who".
- `noun-stack`: three or more nouns chained together, at least two of them plain nouns.
- `noun-as-verb`: a noun used as a verb from a fixed list (footnote, calendar, scope and so on).
- `inanimate-actor`: a thing as the subject of a verb that needs a person (bite, want, decide).

Exit codes: 0 normally, 1 with `--strict` and findings, 2 when spaCy or the model is missing.

One-time setup:

```bash
pip install spacy && python -m spacy download en_core_web_sm
```

Fix each finding that is a real instance of the rule. Leave a finding alone when the
rewrite would be worse, and do not reword a sentence just to clear the checker.

## Limits

The checker uses a dependency parse and word lists. It misses some cases of each rule
and flags some fine sentences, so read every finding before changing the text.
It does not check rare word pairings: that needs a reference corpus, so you must judge
those yourself using the rule above.
