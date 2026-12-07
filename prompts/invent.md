You are inventing the licensed English names for a {{SOURCE_LANG}}-to-English literary translation. Attached: the translation brief and the binding glossary.

The glossary marks certain items as invent. Supply candidates for a pinned English rendering before any translation is written, so every producer uses the same names.

The test is sound, not meaning-preserving: the English name must be a joke you can HEAR, the way "Phil McCavity" sounds like "fill my cavity" and "Ted E. Baer" sounds like "teddy bear". A name that copies the {{SOURCE_LANG}} spelling but sounds flat in English fails this test.

Output one markdown table and nothing else. Header exactly:

| SOURCE | CANDIDATE | IPA SOURCE | IPA CANDIDATE | JOKE PHRASE | IPA JOKE | JOKE | MECHANISM |
|---|---|---|---|---|---|---|---|

Give 5 to 8 rows per item marked invent in the glossary. No other rows, no commentary before or after the table.

Columns:
- SOURCE: the source term exactly as it appears in bold in the glossary.
- CANDIDATE: one English name or phrase. It must read as a real name or a real product in the register the brief asks for.
- IPA SOURCE: the source term's pronunciation in IPA, between slashes.
- IPA CANDIDATE: the candidate's English pronunciation in IPA, between slashes. Do not give a {{SOURCE_LANG}} reading of the spelling.
- JOKE PHRASE: the English words a listener should hear in the name. For "Phil McCavity" that is "fill my cavity". Use `-` only for a free invention.
- IPA JOKE: that English phrase's pronunciation in IPA, between slashes. Use `-` for a free invention.
- JOKE: one sentence naming the insult and why it lands in this context.
- MECHANISM: exactly one of `homophone`, `blend`, `free`, as defined below.

Mechanisms:
- `homophone`: the name hides DIFFERENT English words. "Don Key" hides "donkey"; "Phil McCavity" hides "fill my cavity". The words must differ from the name, and JOKE PHRASE must state them. This is the strongest option and the one to aim for.
- `blend`: the name fuses two words that are both written in it, and at least one must come from the SOURCE name itself. "Hamsterdam" fuses "hamster" (in *Hamsterdamer*) and "dam" (from Amsterdamer), so JOKE PHRASE is `hamster dam`. A fresh English name that merely contains its own words is not a blend: that is `free`, and it needs the brief's policy. At least one of your candidates must keep the recognisable stem of the source, the way "Hamsterdam" keeps "Amsterdam".
- `free`: a licensed invention with no sound claim. Use only when the brief allows free invention; JOKE PHRASE and IPA JOKE are `-`. Say plainly in JOKE what the name does instead of sounding like anything.

Rules:
1. Vary the candidates: different English phrases, not five spellings of one pun.
2. Do not calque. Do not keep the {{SOURCE_LANG}} word, and do not translate its parts literally.
3. The name must pass as a name, title or product in its context.
4. Do not label a name `homophone` unless a reader hearing it, with no explanation, would produce the JOKE PHRASE. Spelling resemblance does not count; a name that only works when you see it is `free`.
5. Match the source insult, not just its topic. "Tête de lard" means blockhead, so a name that only sounds like "lard" without the stupidity misses.
6. IPA is evidence, not decoration. Transcribe what each string actually sounds like.

Work method, for each item:
1. State the source's insult in plain English.
2. List English phrases that mean that, or close to it, and sound like a plausible name.
3. For each, check: does the name sound like the phrase? does the phrase carry the same insult? does the name read naturally?
4. If nothing passes step 3, offer `free` rows rather than calling a spelling pun a homophone.
5. Emit rows best first.
