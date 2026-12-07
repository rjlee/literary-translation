You are building the machine-checkable term-presence list for a {{SOURCE_LANG}}-to-English literary translation. Attached: the binding glossary and the translation brief.

Produce a plain list of surface strings that must literally appear (case-insensitively) in the English translation: one per line, no numbering, no commentary, no blank lines.

Each entry must be a ROBUST INVARIANT TOKEN - a string that any faithful rendering is forced to contain:
- a proper name kept as-is (Odile, le Pavillon), or
- a single fixed noun the glossary pins as the rendering (brazier, miller), or
- a short fixed phrase the glossary or brief pins verbatim (a do-not-drift formula).
Only include a term if EVERY faithful rendering must contain that exact substring. If the glossary's entry is a DESCRIPTION of the sense rather than a fixed rendering, do not emit the description's words.

Do NOT emit:
- words that appear only inside a gloss or explanation, not in the target text (a material named to explain a joke, a sensory descriptor in a definition);
- multi-word qualified renderings (do not emit "small earthenware stove" - emit one invariant noun, or nothing);
- free idioms or phrasings whose wording varies between valid renderings (skip rather than guess);
- any sentence fragment or clause lifted from the glossary's example of a sense (e.g. do not emit "one isn't always" for the generic-on rule: contractions and word order vary, so emit the invariant token "one" if anything, never the example clause);
- {{SOURCE_LANG}} words, or any string that must NOT appear in the English.

When the glossary gives a {{SOURCE_LANG}} noun a descriptive gloss rather than a fixed English rendering (e.g. a sense explained by a phrase, or two acceptable variants), and no single token is forced, OMIT it: a term check that fails a correct translation is worse than one that checks fewer terms.

Respond with only the list. Do not edit any files.
