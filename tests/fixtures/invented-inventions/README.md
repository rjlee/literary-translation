# Corpus fixture: the inventions path

A fully invented, original fixture (no real text) exercising the licensed-invention
path: three glossary items marked *invent*, one per mechanism (homophone, blend,
free), the brief's license-pun policy that licenses the free row, and the blind
hearing verdicts for the homophone. The questions cite the brief's R1 and R2
rulings, so `rulings-check` finds every ruling reachable; R3 is publish-gated
(checked at publish, not at the gate).

- `02_brief/brief.md` - the invented rulings and `Inventions policy: license-pun`.
- `03_glossary/binding.md` - marks the three invent items.
- `03_glossary/inventions.md` - Goody Night (homophone), HamsterBrumaire (blend),
  The Snail Larder (free).
- `03_glossary/hear/verdicts/` - three blind readings of "Goody Night"; two
  report "good night", one reports a wrong phrase, so the 2-of-3 bar passes.
- `03_glossary/hear/prompts/manifest.tsv` - the hearing owner for row s1.
- `06_qa/questions-quality.md` - 18 gate questions, R1/R2 cited.
- `06_qa/rulings-publish.md` - the one publish-scoped ruling (R3).
- `06_qa/terms.txt` - the invented do-not-drift terms list.

The binding/inventions/hearing triple must stay consistent; do not hand-edit it to
make a check pass.
