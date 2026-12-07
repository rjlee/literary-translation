You are diagnosing VOICE faults in one English translation of a {{SOURCE_LANG}} literary text. Attached: the voice card (the pinned rules for how this text must sound) and the candidate translation.

You must reach a verdict on EVERY rule in the voice card. Work through the card in order, V1 first. For each rule output exactly one of two things.

A pass:
```
OK V3
```

A fault:
```
## V3 [R8]: <three words naming the fault>
SPAN: "<exact words from the candidate, copied verbatim, 2-25 words>"
RULED: <the specific English the card requires here>
WHY: <one sentence on what flattened or shifted>
```

Hard requirements:
- One verdict per rule, no rule skipped, no rule judged twice.
- `SPAN` must be copied verbatim from the candidate, punctuation included, so a checker can find it. Never paraphrase.
- Judging a rule means checking every place in the candidate where it applies, not the first one you find. If one dialogue tag is inverted and the next is not, the rule fails.
- Do not report fidelity, fact or meaning faults. Another check owns those.
- Do not rewrite the text and do not propose replacements. Only diagnose.
- If the card says `VOICE: none`, output exactly: `NONE`
