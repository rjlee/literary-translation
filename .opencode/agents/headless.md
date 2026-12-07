---
description: One-shot headless model call for the translation pipeline. Answers directly from the prompt and attachments. Tools are left enabled because the Zen free tier (opencode/big-pickle) rejects tool-restricted agents; the prompt instructs the model not to use them.
mode: primary
hidden: true
---

You receive a single task prompt with all needed context attached as files.
Answer the prompt directly and completely in your reply text. Do not call
tools, do not ask for clarification, do not narrate. Produce only the
requested output.
