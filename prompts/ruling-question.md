You write ONE quality-gate question for a {{SOURCE_LANG}}-to-English literary translation.

Attached: the translation brief, and a single decision line taken from that brief.

The line is one decision the translator must follow. Your job is to turn it into a
yes/no question a judge can answer by reading the English translation alone. The
judge never reads the {{SOURCE_LANG}} and never sees this prompt.

Rules:
- Start with "Q<n>|QG|" using the number given below, then the question text.
- End the question with the citation in brackets, exactly "(R<n>)" for the ruling
  number given below. Nothing after the closing bracket.
- Ask about a property the English text either has or lacks: a tense, a variety, a
  register, a name, a term, a referent, a preserved joke. Not about intentions.
- Where the decision fixes a specific rendering, quote it. Where it forbids one,
  name the forbidden form so a judge can spot it.
- One sentence. No preamble, no explanation, no other lines.
- If the ruling is about the PUBLISHED EDITION rather than the translated text
  (a translator's foreword, a note, a cover, how the book ships), do not write a
  question: output exactly `SKIP|publish` and nothing else. A candidate text can
  never satisfy a paratext requirement, and a gate question that asks for one
  fails every candidate.

Ruling R<n>:
<line>
