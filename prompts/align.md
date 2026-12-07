You are checking translation COVERAGE sentence by sentence. Attached: a numbered list of the source sentences (S1, S2, ...), one English translation candidate, the approved binding glossary, and the translation brief.

For EACH numbered source sentence, find where it is carried in the English and judge:
- OK: every fact, image, clause and entity of that source sentence is present in the English (wording is free).
- MISSING: the source sentence, or a whole clause of it, has no counterpart in the English.
- CHANGED: the English carries the sentence but substitutes a concrete entity or attribute for a different one - a name, trade, object, colour, number, or image (e.g. "miller" -> "blacksmith").

The binding glossary pins the required English rendering of its terms. If a candidate uses the rendering the glossary specifies, that sentence is OK, never CHANGED - even when that rendering is not the literal or cognate one (e.g. the glossary prescribes "red velvet sash" for « ruban de velours », so "red velvet sash" is OK, not a material change; a false friend rendered to its real sense is OK). CHANGED is only for a candidate that substitutes its own different entity or attribute instead of either the source's word or the glossary's pinned rendering.

The brief is authoritative over the source. Where the brief explicitly requires or licenses a rendering that differs from the source - its "Licensed fact changes" list, a mandated joke name in place of a real name, a mandated generalisation such as "caimans" -> "alligators", a mandated idiom such as "huit jours" -> "a week", or a licensed omission - a sentence that follows the brief is OK, never MISSING or CHANGED. A brief-licensed difference is not an omission or a substitution.

Output exactly one line per numbered source sentence, in order:

S1|OK|
S2|MISSING|
S3|CHANGED|"the English phrase" vs « le français » - what changed

No preamble, no trailing commentary, no markdown. Only the S-lines, one per source sentence.
