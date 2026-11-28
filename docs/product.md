# Product specification

## Positioning

sshtune is a local-first IDE for OpenSSH client configuration, not an SSH session manager. Its audience includes command-line users, developers, administrators and infrastructure engineers. The native configuration files remain authoritative.

## User workflows

1. Open the default SSH configuration or a chosen root; discover included files without requiring the configuration to be valid.
2. Edit structured Host, Match and global directives, or edit exact source text. Preserve untouched bytes, comments, unknown directives, file order and boundaries.
3. Inspect an explicit host/user/port context independently of the selected rule. Display effective values, matched blocks, source links, defaults and uncertainty.
4. Explain precedence and distinguish scalar, accumulating and mutually exclusive directives.
5. Preview changes, validate with the selected OpenSSH version, then save with revision checks and recovery.
6. Navigate multiple unsaved files and compare before/after effective values across known hosts and user-provided test targets.
7. Diagnose syntax, inaccessible files, potentially ineffective settings and security concerns. Separate verified errors from advisory findings.

## Initial scope

- Reuse GTK4/libadwaita structured, raw and effective views.
- Default and arbitrary configuration roots; safe single-file editing and Include navigation.
- Explicit inspection targets, OpenSSH evaluation, provenance confidence, diagnostics and safe saves.
- Untrusted configuration opens without executing commands. Background evaluation must not run arbitrary commands; report incomplete evaluation explicitly.
- Local storage only; no account, cloud service or proprietary configuration format.

## Follow-up scope

Multi-document drafts and combined overlay evaluation, cross-workspace host inventory, impact reports, history/restore UI, policy-based security checks, optional CLI/CI linting and Git integration. Linux first; verify macOS and Windows before claiming support.

## Non-goals

Embedded terminal, SFTP, connection registry, credentials vault, session management, server-side sshd_config editor. Do not silently rewrite user files or claim exhaustive wildcard coverage.

## Release acceptance

A user can open, inspect, edit and save a configuration with no SSH Pilot installation. Tests cover byte preservation, malformed input, nested/conditional Includes, concurrent changes, symlinks, native OpenSSH parity, execution consent and GUI workflows. No unresolved critical security or data-loss bugs.
