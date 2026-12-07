# Corpus fixture: a real text's authoring artefacts

Maupassant, *Le Papa de Simon*. 206 words. The artefacts here were produced by
`prep` against the real roster, not written to satisfy a checker:

- `02_brief/brief.md`: 34 numbered decisions, 10-row reader-bridge table with INFER
- `03_glossary/binding.md`: 20 binding items, each traceable to a ruling
- `03_glossary/voice-card.md`: 11 voice rules
- `06_qa/questions-quality.md`: 18 gate questions, every ruling cited
- `06_qa/terms.txt`: the do-not-drift terms list
- `06_qa/mutants/`: the eight planted faults + `KEY.md`, built from a first draft
- `_jury/calib/`: the 27 verdicts that certified the set (3 judges x 9 candidates)

## Why it exists

Every other fixture is prose we wrote to satisfy the check. That is how defect 18
hid: `prompts/brief.md` never asked for `[Rn]` decisions, and the mock
brief had none, so `rulings-check` passed vacuously for a whole run. A brief the
model actually wrote is the only input that can catch that class.

## Do not edit these files to make a check pass

If a rule change makes this fixture fail, one of two things is true: the rule is
wrong, or the fixture records a run that the current rules would refuse. Decide
which, record the decision, and re-derive the fixture from a new run. Hand-editing
it to green is exactly the failure this fixture was added to prevent.

A live text run was the rig these came from; it is not a deliverable and is not
required by the tests.
