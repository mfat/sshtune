# Development roadmap

Milestones are dependency-ordered, not date commitments.

## M0 — Standalone proof of concept

Define a typed backend interface matching the existing editor's three main operations; build a minimal local backend with a temporary fixture. Run the current window without SSH Pilot daemon or live user configuration. Verify open, edit, inspect and save. Record dependency closure and upstream licensing.

## M1 — Shared core

Extract document, draft/history, graph discovery, safe storage, typed result models, platform helpers and native evaluator. Preserve existing test behavior. Address execution safety and byte preservation before evaluating or editing real user files. Add source confidence and cancellation contracts.

## M2 — Shared GUI

Reuse existing GTK views and resources; separate host callbacks/preferences, document and evaluation controller responsibilities. Establish a standalone shell. Prove shared packages contain no sshpilot imports. Prepare an independently reviewed SSH Pilot adapter migration with parity tests; do not fork the editor.

## M3 — Beta

Open arbitrary configuration roots with explicit user/system policy. Implement explicit target controls, workspace trust, file conflict notices and diagnostics. Deliver local-only Linux build. Validate on real configurations and automated GUI scenarios; do not expose unsafe background command execution.

## M4 — Differentiated public release

Support multiple unsaved drafts, combined overlay evaluation, known-host inventory, before/after effective-value diffs, change-impact analysis and persistent backup/restore history. Package and document supported platforms. Audit security and usability before release.

## Release gates

- No destructive changes to untouched config content; test round trip from disk through save.
- Native effective value parity across supported OpenSSH versions and contexts.
- Unknown provenance and blocked execution visibly distinct from success.
- Revision-aware writes, symlink handling, permission preservation, backup/restore, concurrent modification safety.
- Automated headless unit and GTK integration tests; failing critical tests block releases.
- No SSH Pilot installation required; independent packaging verified.
- No private hostnames, keys, tokens or configuration contents in fixtures, logs or telemetry.

## Later

CLI/CI linting, policy profiles, Git integration, cross-platform expansion. Review scope after beta feedback.
