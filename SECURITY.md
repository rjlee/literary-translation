# Security policy

## Reporting a vulnerability

Please report security issues privately using GitHub's
**[private vulnerability reporting](https://github.com/rjlee/literary-translation/security/advisories/new)**
— do not open a public issue for something exploitable.

That channel is the only supported one. Expect an acknowledgement when the
report is read; this is a personal project, not a service with an SLA.

## Scope

This repository is an offline pipeline plus its test suite. It ships no server,
no credentials, and no network listener, and the test suite makes no network
calls. The realistic surface is:

- **Prompt/artefact handling** — a malicious source text or model output
  steering the pipeline into writing outside the run directory, or into a
  verdict the deterministic checks would otherwise refuse. Anything that makes
  a gate pass without the evidence it claims is a security bug, not a quality
  bug.
- **Path handling** — the CLI reads source files and writes run artefacts from
  paths it is given. Escaping the declared run directory, or following a
  symlink it should refuse, is in scope.
- **Supply chain** — the project is standard-library-only by design: no
  third-party runtime dependencies. A change that introduces one is a policy
  violation. Model calls go through the external `opencode` CLI, which is out
  of scope here.

## Out of scope

- Translation quality, mistranslations, or a model producing poor prose. The
  pipeline gates *evidence*, not taste; see `docs/pipeline-overview.md`.
- Anything requiring an already-compromised machine, or a modified local
  `.env`/roster the operator controls.
- Findings that depend on running the live pipeline against a text you supply.

## Supported versions

The repository is developed on `main`; fixes land there. There are no
maintained release branches and no tagged releases yet.

## What this project will not do

- Publish a translation without human approval — `publish` refuses
  unconditionally in single-model mode, and CI never runs a live text.
- Accept a credential, a private run artefact, or a real `texts/` tree into
  version control: those paths are gitignored, and secret scanning with push
  protection is enabled on the repository.
