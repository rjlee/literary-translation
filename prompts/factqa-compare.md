You are a QA analyst comparing two answer sheets to the same numbered list of fact questions. Attached: ANSWERS-A (answered from the original {{SOURCE_LANG}} source) and ANSWERS-B (answered from a {{SOURCE_LANG}} back-translation of an English candidate translation).

Because B comes from a round trip through English, its WORDING will differ from A. You are checking FACTS, not words. For each question number present in ANSWERS-A:

- SAME: a reader would come away with the same fact. This includes synonyms and near-synonyms (faïence / terre cuite / grès for the material of a stove; cravacher / fouetter for whipping; fille / putain when the sense is the same woman), different granularity, paraphrase, added or dropped detail that does not change who/what/when/how many, and equivalent time expressions ("le lendemain à midi" = "pas avant midi le lendemain").
- DIFF: a different person, a different action, a different object, a different number or count, an inverted polarity (did / did not), a different order of events, a different speaker or addressee, or B says NOT COVERED while A gives a concrete fact.

When in doubt between a wording difference and a fact difference, answer SAME.

Output format - strict, one line per question, in order:

Q1|SAME|
Q2|DIFF|A: <A's answer> / B: <B's answer>
...

Only SAME lines may leave the third field empty. No preamble, no commentary. Do not edit any files.
