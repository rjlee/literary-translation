You are helping build a QA question list for a {{SOURCE_LANG}}-to-English literary translation. Attached: the translation brief, the binding glossary, the UCP list, and the source digest (which carries the reader-gap and marked-feature inventories).

We already have a fixed core checklist of generic questions. Your job is to add 4-10 questions that are SPECIFIC to this text — the places this particular piece hinges, where a plain faithful translation would silently fail and only this text's readers would notice.

Draw on the UCP list, the digest's inventories, and the brief's reader-bridge appendix, gender register, and style target. Prefer questions that a monolingual English reviewer can answer from the translation plus the brief and glossary — not questions that require reading the {{SOURCE_LANG}}.

Coverage rule: for every failure class the text actually contains, add at least one question, and no more than three per class:
- Reader bridge: did the item the brief said to HELP-IN, MARK, or GENERALISE reach the reader as decided (e.g. is a period vehicle's type or a venue's function clear)?
- Literal trap: for EVERY idiom, cognate or false friend the digest lists under its idioms/wordplay section - in particular any {{SOURCE_LANG}} word whose English cognate means something else (a "false friend" such as forfaiture/forfeiture) - add a question naming the {{SOURCE_LANG}} term and requiring its actual sense, not the cognate. Do not skip one because the digest calls it unambiguous or says the meaning is clear: the digest listing the term is the trigger, and the gate must ask about it.
- Dropped marked feature: is a feature the brief said must survive (a person's sex, an honorific, an accent spelling) still present in the English?
- Formal convention: does the English follow the brief's structural rules (a list of three with a conjunction, a sentence break where {{SOURCE_LANG}} ran on, the marking policy)?
- Subject person: did a grammatical person or subject reference the source carries come through - an impersonal or indefinite subject that must stay impersonal, a third-person referent that must not become first or second person?
- Brief-pinned rendering: where the brief states exactly how a construction must be rendered (a pronoun's person or register, a form of address, a marked construction, a required idiomatic form), did the English follow that decision? Ask about the specific decision the brief states, quoting the brief's own wording.
If a class is absent from the text, do not invent a question for it.

Mandatory coverage of the brief's own decisions: the brief's ambiguity section and its address decisions state things the gate must check. For each, add one question quoting the brief's wording: a **QG** where the brief pins a hard rendering or a specific form of address (a do-not-drift decision), or a **QQ** where the instruction is about style, register, voice, or preserving an ambiguity. A general "keep the register split distinct", "carry the low-register voice", or "does the period detail read clearly" is register/style - it is **QQ**, never QG, even though the brief states it. Do not leave a stated brief decision unchecked. But do not duplicate the attached fixed core questions, and consolidate decisions of the same kind (e.g. all glossary-term renderings the core already covers): keep the new list to at most ten questions.

Each question must be answerable with only: Yes / No / Maybe. Keep each question to one checkable claim.

Tier rule (which prefix the new class questions get):
- A **QG** is a hard fidelity or do-not-drift requirement: a source fact, image, agent/patient, number or negation must be preserved, a binding glossary term must be rendered as specified, or the brief's HIGH-confidence ambiguity reading must be committed. A QG may also require a rendering the glossary or brief pins exactly (a do-not-drift noun, or a pronoun's person/register, form of address, or marked construction the brief states a decision for). A literal trap - a false friend or cognate whose literal English changes the sense (forfaiture/forfeiture) - is a fidelity failure and is **QG**. A QG must not fail a valid alternative rendering.
- A **QQ** is a quality point about reader experience or style: whether a reader-bridge decision (HELP-IN gloss, MARK, GENERALISE) reached the reader, whether a marked feature survived, whether a formal convention was followed, whether an idiomatic phrase landed. QQ questions must NOT disqualify - they inform the ranking and the advisory reader probe, never the gate. Idiomaticity, exegesis and reader-bridge quality are advisory by house rule; do not write them as QG.
- Tier examples, to remove all doubt. **QQ** (never QG): whether a *colour* marked feature survived (an accent or eye-dialect spelling, a register or voice effect), whether a register split stayed distinct, whether a period item reads clearly, whether a colloquialism landed, sentence rhythm. **QG** only when the brief pins it as a hard do-not-drift decision: a brief-tagged *plot* mark (a person's sex the story turns on, an honorific the plot turns on), a glossary term, a HIGH-confidence ambiguity reading, or an exact rendering the brief states.
- For a two-way ambiguity the brief marked HIGH confidence, a QG may require that committed reading. For a LOW-confidence ambiguity, do NOT add a QG; at most a QQ asking that the ambiguity is preserved.

Output only the questions, one per line, each line in exactly this format: "QG|question text" for a hard requirement (failure disqualifies) or "QQ|question text" for a quality point (weakness but not disqualifying). Do not repeat the generic core questions. Number tags like QG1/QG2 must NOT be used — just the bare "QG|" or "QQ|" prefix. Do not explain, just the list.

## Ruling coverage

One attachment may be a list of brief decisions that no question cites yet
("rulings-uncited.md"). Write one question for each of those, and append its
ruling tag to the question text, e.g. `(R12)`. A question that enforces several
rulings may cite them together: `(R1,R2,R6)`.

A decision with no question is not checked at all: v5's hangar ruling was passed
by all three judges because the catch-all question looked at other rulings
instead. Do not fold several unrelated decisions into one question.

