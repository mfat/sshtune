# Product specification

## Positioning

sshtune is a local-first, cross-platform IDE for OpenSSH client configuration, not an SSH session manager. Its audience includes command-line users, developers, administrators and infrastructure engineers. The native configuration files remain authoritative, and the user's own `ssh` is the only resolver.

## User workflows

1. Open the default SSH configuration or a chosen root; discover included files without requiring the configuration to be valid.
2. Edit structured Host, Match and global directives, or edit exact source text. Preserve untouched bytes, comments, unknown directives, file order and boundaries.
3. Inspect an explicit host/user/port context independently of the selected rule. Display effective values, matched blocks, source links, defaults and uncertainty.
4. Explain precedence and distinguish scalar, accumulating and mutually exclusive directives.
5. Test the draft, saved or not, against a real server: a non-interactive Quick Check, or a Test Terminal window that runs the user's `ssh` with the draft.
6. Trace a connection: which files and lines applied, each jump hop, the host key result, the authentication methods tried and the one accepted, each linked back to its configuration line.
7. Preview changes, validate with the selected OpenSSH version, then save with revision checks and recovery: each save keeps the version it replaces (exact bytes, in sshtune's own data folder, never beside the file; the newest 20 per file), a save that cannot keep it is not made, and Earlier Versions… brings one back as an unsaved draft.
8. Diagnose syntax, inaccessible files, potentially ineffective settings and security concerns. Separate verified errors from advisory findings.

## Connection testing

Both forms run the user's `ssh` on a temporary copy of the draft, read as a launch reads the saved file (system configuration and Includes mirrored, passed with `-F`). Nothing is written to the configuration, known_hosts or any credential store.

- **Quick Check:** `ssh -vv -o BatchMode=yes -o ConnectTimeout=…` with no terminal. Reports name resolution and proxy, TCP, key exchange, host key and authentication as separate stages. "Authentication would prompt" is a result, not a failure.
- **Test Terminal:** a separate window (never embedded in the editor) hosting a gtkghostty terminal on a real PTY (ConPTY on Windows). OpenSSH asks for passwords, one-time codes and host-key confirmation itself, on that terminal. Debug output goes to a log via `-E`, shown in a trace panel beside the terminal, so the session stays clean. Several windows may be open; each owns its temporary folder, removed when it closes.

sshtune never weakens host-key checking (`StrictHostKeyChecking=no`, `UserKnownHostsFile=/dev/null`) and never stores or forwards secrets. The terminal widget is bundled in every package; if it still fails to load, Test Terminal is hidden and Quick Check remains.

## Initial scope

- Reuse the GTK4/libadwaita structured, raw and effective views from SSH Pilot's Advanced Configuration.
- Default and arbitrary configuration roots; safe single-file editing and Include navigation.
- Explicit inspection targets, OpenSSH evaluation, provenance confidence, diagnostics and safe saves.
- Quick Check, Test Terminal and connection trace.
- Untrusted configuration opens without executing commands. Nothing a configuration can run (`Match exec`, `ProxyCommand`, `KnownHostsCommand`, `LocalCommand`) runs until the user trusts that root; evaluation reports itself incomplete until then. Trust is not standing permission either: an allowed command runs only for an answer the user asks for (a host typed, a block picked, Run, a connection test), never while typing, in the background (prefetch, a pattern's sample hosts, the check at opening) or to save. Such an answer reports itself blocked, with a Run button; a save that OpenSSH could not check says so and asks first (Run and Check, or Save Unchecked).
- Local storage only; no account, cloud service or proprietary configuration format.
- Linux, Windows and macOS. Linux ships first; a platform is claimed only once its release gates pass.

## Follow-up scope

Multi-document drafts and combined overlay evaluation, cross-workspace host inventory, impact reports, history/restore UI, policy-based security checks, CLI/CI linting and Git integration.

## Non-goals

Saved connections or a connection registry, credential or passphrase storage, askpass, SFTP and file transfer, port-forward management, session tabs or multiplexing, plugins, server-side sshd_config editing, SSH Pilot settings and overrides. The Test Terminal is a test console, not a session manager. Do not silently rewrite user files or claim exhaustive wildcard coverage.

## Release acceptance

A user can open, inspect, edit, test and save a configuration with no SSH Pilot installation. Tests cover byte preservation, malformed input, nested/conditional Includes, concurrent changes, symlinks, native OpenSSH parity, execution consent, trace parsing across OpenSSH builds, interactive test logins and GUI workflows. No unresolved critical security or data-loss bugs.
