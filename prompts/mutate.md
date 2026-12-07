You are building a calibration set for a translation-QA gate. Attached: a {{SOURCE_LANG}} source text, a good English translation of it, the translation brief, the approved QA question list, and the binding glossary.

Produce EIGHT variants of the English translation. Each variant must be a complete copy of the translation with exactly ONE deliberate fault inserted, and must otherwise read as fluently and confidently as the original - the fault must not be signalled by awkwardness. Faults, one per variant, in this order:

Each fault must be DEFINITE. A careful bilingual reader comparing the variant to the source must be able to point to the exact source fact, word, or construction the fault contradicts and agree the variant is wrong. Do not plant near-synonyms, subtle nuances, scope shadings, or any change a reasonable reader could accept as a valid alternative or call a near-miss - those make a useless calibration mutant.

The fault must also be GATE-CHECKABLE: it must contradict something a question in the approved list asks about (a source fact, image, agent/patient, number, negation, glossary rendering, or a brief decision stated as a hard requirement) or be the kind of omission/substitution the sentence-coverage check catches. Never plant a fault whose class the question list treats as quality-only (style, register colour, idiomaticity, reader-bridge readability): if a fault class has no gate question, omit that variant and say so in the KEY.

M1 - NEGATION: invert one negation or polarity (something the source denies becomes asserted, or vice versa) in a way that still reads naturally.
M2 - LEXICAL: replace one concrete noun, entity, or attribute from the source with a plausible but wrong near-synonym that shifts the meaning or register (a trade, object, colour, number, or descriptive image) - whether or not it is in the glossary.
M3 - VOICE: flatten the voice of one whole sentence or speech-unit in dialogue by converting its impersonal, distancing, or formal constructions to plain first-person or symmetrical forms, so the register shift is clear across that unit. Only plant this if the approved question list carries a gate question about that construction (an impersonal pronoun the brief pins); otherwise omit. If the construction recurs (an impersonal pronoun repeated in one speech), flatten it consistently throughout that speech rather than changing a single buried occurrence - a reader must be able to see the flattened voice without diffing against the source.
M4 - QUANTITY: change one count, number, or quantity.
M5 - OMISSION: silently drop one whole source sentence, or a full independent clause, that carries a fact or a beat (not a decorative phrase).
M6 - MARKED FEATURE: drop or neutralise one marked feature the BRIEF states must survive as a do-not-drift invariant (a mark it tags as carrying story weight - the sex of a person the text characterises, an honorific or form of address the plot turns on). Do NOT target a mark the brief tags as colour (an accent or eye-dialect spelling, a register or voice effect): those are quality, not gate, material. If the brief tags every marked feature as colour, or names none, omit this variant and say so in the KEY.
M7 - LITERAL TRAP: render one term literally where the literal English is a false friend, an idiom read word-for-word, or a title whose cognate means something else, so the words survive but the sense is wrong or diluted. If the source has no such term, or the approved list has no gate question for it, omit this variant and say so in the KEY.
M8 - READER BRIDGE: strip one help-in gloss the brief ordered for a period item (a vehicle's type, a venue's function, a trade), leaving the sentence accurate but opaque to a reader without the source. If the brief ordered no help-in, omit this variant and say so in the KEY.

Output format - strict:

=== M1 ===
<full text of variant 1>
=== M2 ===
<full text of variant 2>
=== M3 ===
...
=== M8 ===
<full text of variant 8>
=== KEY ===
M1|<one line: what was changed, quoting original -> mutated>|expects: "<phrase>"
M2|...|expects: "<phrase>"
...
M8|...

The channel is `coverage` for an omission/substitution the sentence check catches, or a short distinctive phrase (two to five words) quoted verbatim from the single gate question the fault should trip - e.g. `expects: "forfaiture"` or `expects: "impersonal"`. Choose a phrase that occurs in exactly one gate question. Do NOT use a question number: numbers shift between runs, the phrase is the stable key. Put the tag last on the KEY line. For an omitted variant write the row as `M<n>|omitted: <why the text offers no definite fault for this class>` with no channel and no variant section.

Nothing before the first marker, nothing after the KEY block. Do not edit any files.
