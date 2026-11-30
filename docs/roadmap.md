# Development roadmap

Milestones are dependency-ordered, not date commitments.

## M0 — Standalone proof of concept

**Done 2026-11-30.** The window runs on `LocalBackend` with no SSH Pilot; open, edit, effective values and save verified on Xvfb; core tests migrated (300 pass); architecture tests pin no `sshpilot` import and a GTK-free core. Carried to M1: per-root trust (saved `Match exec` is still trusted as in SSH Pilot), removal of the override parameters and SSH Pilot wording in docstrings; to M2: the GUI test suite.

Copy the editor and its core (see [architecture](architecture.md)), replace the daemon client with `LocalBackend`, and cut the SSH Pilot imports. Run the window on a scratch configuration with no SSH Pilot installed and no live user configuration. Verify open, edit, inspect and save. An architecture test proves no `sshpilot` import remains. Record origin and licensing in NOTICE.

## M1 — Core hardening

Byte-exact reads, per-root trust that gates every configuration command, cancellation, and visible "unknown source" instead of guessed provenance. Migrate the core tests. Add a small CLI (`sshtune check <root> --host <name>`) to prove the core runs without GTK. Address execution safety and byte preservation before evaluating or editing real user files.

## M2 — Standalone app

Open arbitrary roots with explicit user/system policy, recent roots, an explicit host/user/port target separate from the selected block, file-conflict notices and diagnostics (unused lines, missing or loosely permitted keys, unreachable Includes). Validate on real configurations and automated GUI scenarios.

## M3 — Connection testing

Trace parser with fixtures from several OpenSSH builds; Quick Check; then the Test Terminal window with its trace panel. Verified against a throwaway sshd: password, key with passphrase, one-time code, ProxyJump chain, unknown and changed host keys, and cancel. On Linux, Windows and macOS.

## M4 — Packaging and beta

Copy SSH Pilot's gtkghostty bundling (vendored `subprojects/gtkghostty`, `update-gtkghostty.sh`, pin test, private libdir, Windows zip, macOS CI build; see [architecture](architecture.md#bundling-gtkghostty)). Linux packages first (deb, rpm, AppImage, Arch, and a portal-based Flatpak: see [architecture](architecture.md#flatpak-portals-first)), then Windows and macOS, each with gtkghostty loading. Translations ship with the messages module. Audit security and usability before release.

## M5 — Differentiated release

Multiple unsaved drafts, combined overlay evaluation, known-host inventory, before/after effective-value diffs across hosts, change-impact analysis, persistent backup/restore history.

## Release gates

- No destructive changes to untouched config content; test round trip from disk through save.
- Native effective value parity across supported OpenSSH versions and contexts.
- Unknown provenance, blocked execution and untrusted roots visibly distinct from success.
- No configuration command runs before the root is trusted; no test weakens host-key checking or stores a secret.
- Revision-aware writes, symlink handling, permission preservation, backup/restore, concurrent modification safety.
- Test folders private and removed after use.
- Automated headless unit and GTK integration tests; failing critical tests block releases.
- No SSH Pilot installation required; independent packaging verified per platform before that platform is claimed, with the bundled gtkghostty loading in each package.
- No private hostnames, keys, tokens or configuration contents in fixtures, logs or telemetry.

## Later

CLI/CI linting, policy profiles, Git integration. Review scope after beta feedback.
