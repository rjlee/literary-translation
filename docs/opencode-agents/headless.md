# Runner agents

`literary-translation call` selects the opencode agent by model (hybrid), because the Zen
free tier (`opencode/big-pickle`) rejects any agent that restricts the tool set
(403 "free tier can only be used from within OpenCode"):

| model | agent | tools |
|---|---|---|
| `opencode/big-pickle` | `headless` | enabled (prompt keeps the model in answer-only mode) |
| everything else | `headless-strict` | all denied |

`LT_AGENT` overrides the choice for experiments.

Both agent bodies are the same system prompt: answer directly from the prompt and
attachments, do not call tools, do not narrate. `literary-translation call` extracts only `text`
events.

## `headless` (tool-enabled) — canonical: `.opencode/agents/headless.md`

> The project ships these two agent files in `.opencode/agents/` so the pipeline
> is self-contained (and the agents are visible in the OpenCode Desktop / TUI
> sessions opening this repo). A global install of the same files under
> `~/.config/opencode/agent/` is still read; the project copies take precedence.

```markdown
---
description: One-shot headless model call for the translation pipeline. Answers directly from the prompt and attachments. Tools are left enabled because the Zen free tier (opencode/big-pickle) rejects tool-restricted agents; the prompt instructs the model not to use them.
mode: primary
---

You receive a single task prompt with all needed context attached as files.
Answer the prompt directly and completely in your reply text. Do not call
tools, do not ask for clarification, do not narrate. Produce only the
requested output.
```

## `headless-strict` (tool-denied) — canonical: `.opencode/agents/headless-strict.md`

```markdown
---
description: One-shot headless model call for the translation pipeline, tools denied. Used for every engine except the Zen free-tier model (which rejects tool-restricted agents). Answers directly from the prompt and attachments.
mode: primary
permission:
  bash: deny
  read: deny
  glob: deny
  grep: deny
  list: deny
  edit: deny
  write: deny
  webfetch: deny
  websearch: deny
  task: deny
  skill: deny
  todowrite: deny
  question: deny
  doom_loop: deny
  lsp: deny
  mcp: deny
  external_directory: deny
---

You receive a single task prompt with all needed context attached as files.
Answer the prompt directly and completely in your reply text. Do not call
tools, do not ask for clarification, do not narrate. Produce only the
requested output.
```
