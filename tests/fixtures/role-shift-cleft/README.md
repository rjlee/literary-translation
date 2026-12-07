# Role-shift cleft stress fixture

A controlled test for the fidelity gate's role questions, particularly the
narrow cleft question.

The French has one cleft construction with two coordinated relative clauses:

> Ce fut la jeune fille qui tenait compagnie au vieil homme et qui porta la
> nouvelle au village.

Both verbs belong to the young woman. The old man is the object of the first
verb. `correct.en.md` keeps that assignment. `shifted.en.md` is fluent English
that keeps every action and object but makes the old man the subject of both
verbs:

> It was the old man who kept the young woman company and who carried the news
> to the village.

This is the failure shape: the surface words look faithful, but the
functional role has moved across the cleft. A judge that checks only that the
actions and objects are present can mark the general question Yes.

## Run it

```sh
bin/judge-stress.sh
```

The harness builds the question list from `prompts/judge-core.md`, finds both
the general "Who does what to whom" question and the narrow "cleft or relative
construction" question by their text, and calls the live fidelity judge. It
passes only when the correct target gets Yes and the shifted target gets No on
the narrow question; the general question's verdict is printed beside it.

The general question failed on the shifted target in one judge in the panel
(it answered Yes and claimed the English preserved both roles); the narrow
question was added for that miss. Re-run against the narrow question, that
judge answered No on the shifted target and named the promotion, so the miss
closes without changing the model.

Any model ids after the command select the panel; with no ids, the harness
uses `$JUDGES` if it is set, then the shipped default panel:

```sh
bin/judge-stress.sh opencode-go/glm-5.3-flash
JUDGES="opencode-go/glm-5.3-flash opencode-go/qwen3.8-flash" bin/judge-stress.sh
```

This is a diagnostic, not part of the unit suite. The unit suite checks the
fixture shape; the live call checks the model.
