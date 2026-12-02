# Development roadmap

Milestones are dependency-ordered, not date commitments.

## M0 — Standalone proof of concept

**Done 2026-11-30.** The window runs on `LocalBackend` with no SSH Pilot; open, edit, effective values and save verified on Xvfb; core tests migrated (300 pass); architecture tests pin no `sshpilot` import and a GTK-free core. Carried to M1: per-root trust (saved `Match exec` is still trusted as in SSH Pilot), removal of the override parameters and SSH Pilot wording in docstrings; to M2: the GUI test suite.

Copy the editor and its core (see [architecture](architecture.md)), replace the daemon client with `LocalBackend`, and cut the SSH Pilot imports. Run the window on a scratch configuration with no SSH Pilot installed and no live user configuration. Verify open, edit, inspect and save. An architecture test proves no `sshpilot` import remains. Record origin and licensing in NOTICE.

## M1 — Core hardening

**Done 2026-11-30.**
- Per-root trust (`core/trust.py`): no `Match exec` command runs, saved ones included, until allowed word for word; the evaluation graph covers the draft, its includes, the root (when an included file is edited) and the system file with its includes. Window: "Allow" banner; CLI: `--allow-exec` / `--trust`. A real `ssh -G` parity test checks every command OpenSSH ran was one sshtune asked about.
- Probe queries run one after the other when commands are involved (no command runs twice at once).
- Relative `Include` resolves in `~/.ssh` for every root, as OpenSSH does (verified with OpenSSH 10.2); the M0 build showed the wrong file for roots outside `~/.ssh`.
- Provenance: a value with no known source says so; a failed source walk is reported (`sources_complete`); `-l`/`-p` values come from the command line, and the lines they beat show no effect (previously claimed as applied).
- Settings overrides, forced options and Isolated Mode removed; dead SSH Pilot code pruned.
- `sshtune check` (no GTK): exit 0 / 1 / 2 (rejected) / 3 (untrusted commands), `--json`.
- 318 tests pass.

Carried to M2: a way to withdraw trust in the window; marking sources found by sshtune's own walk (not reported by OpenSSH) as inferred; the GUI test suite.

Byte-exact reads, per-root trust that gates every configuration command, cancellation, and visible "unknown source" instead of guessed provenance. Migrate the core tests. Add a small CLI (`sshtune check <root> --host <name>`) to prove the core runs without GTK. Address execution safety and byte preservation before evaluating or editing real user files.

## M2 — Standalone app

**Done 2026-11-30.**
- App: main menu (Open…, Open ~/.ssh/config, Recent, Allowed Commands…, About, Quit); one window per configuration; recent configurations kept.
- Explicit target: the host field takes `[user@]host[:port]` (bracketed IPv6 for a port); the command shown is the one `ssh` would get, `-F <root>` included for roots outside `~/.ssh`.
- Files changed on disk: watched; reloaded quietly without unsaved changes, a banner with Reload otherwise; the window's own saves are recognised by revision.
- Problems (`core/diagnostics.py`, GTK-free): config files ssh refuses (owner, world/group writable — checked as OpenSSH 10.2 checks them, verified in a sandbox), Includes that match nothing, missing key files, private keys others can read. Header button with a list that jumps to the line; also `sshtune lint` (exit 0/1/2/3, `--json`, `--strict`).
- Allowed Commands dialog: take trust back per command.
- Sources found by sshtune's own reading (lines in included or system files) are marked inferred (Effective tooltip, CLI).
- Checked on the demo profile's configuration and the developer's own `~/.ssh/config` (no false findings).
- 338 tests pass. GUI tests (`tests/gui`, 6) written and not yet run: `scripts/run-gui-tests.sh`.

Open arbitrary roots with explicit user/system policy, recent roots, an explicit host/user/port target separate from the selected block, file-conflict notices and diagnostics (unused lines, missing or loosely permitted keys, unreachable Includes). Validate on real configurations and automated GUI scenarios.

## M3 — Connection testing

**Done 2026-11-30 on Linux; macOS and Windows 2026-12-01/02** (CI runners, against each system's own sshd through scripts/local-sshd-rig.py: unit, rig and real-GTK window tests, the Test Terminal's passphrase login included).
- Trace parser (`core/trace.py`) with fixtures from OpenSSH 8.9, 9.2, 10.2 and 10.6 against the auth rig.
- Quick Check (`core/connection_test.py`): BatchMode, fresh connection (no multiplexing, forwards or LocalCommand), outcome in plain words, "Open Test Terminal" when only typing gets further.
- Test Terminal: gtkghostty in its own window, trace panel beside it; all ssh diagnostics (jump hosts' too) to the log through `sh`, prompts in the terminal.
- Everything the connection would run (ProxyCommand, KnownHostsCommand, LocalCommand, Match exec; jump hosts' included) waits for trust.
- Verified against the auth rig: key, passphrase key, password, passphrase + one-time code, ProxyJump, refused, unknown name, unknown host key (answered no), changed host key, Stop. Rig tests: `SSHTUNE_RIG=1 pytest tests/rig`.
- Found on the way: the bundled check-mark icon (also the Effective tab's) drew nothing under Adwaita, which lacks that icon; replaced.
- macOS and Windows: trace fixtures from macOS ssh 9.9p2 and Win32-OpenSSH 9.5p2. Windows: the Test Terminal runs ssh through sshtune's own relay (`sshtune _ssh-log`), because Win32-OpenSSH keeps an `-E` log unreadable until it exits; jump hosts' diagnostics land in the log too. Found on the way: a key ssh ignores for its permissions read as "needs its passphrase" (every platform); Win32-OpenSSH's doubled backslashes in logged paths, and its refused connection reported at the banner exchange; the editor's evaluations cancelled Quick Check's own (slow machines); `sshtune check` printed `--allow-exec` with doubled backslashes on Windows.
- Flatpak: the host PTY helper (M4).

Trace parser with fixtures from several OpenSSH builds; Quick Check; then the Test Terminal window with its trace panel. Verified against a throwaway sshd: password, key with passphrase, one-time code, ProxyJump chain, unknown and changed host keys, and cancel. On Linux, Windows and macOS.

## M4 — Packaging and beta

**In progress.** Done 2026-11-30: meson build and install (launcher, `build_config.py`, desktop entry, AppStream metainfo — both validated by `meson test` — app icon, screenshot, po scaffolding); gtkghostty v0.4.0 vendored and built into `<libdir>/sshtune` with libghostty-vt, loaded privately (verified: an installed copy with no GI paths set runs the Test Terminal against the auth rig); `scripts/update-gtkghostty.sh` and a pin test. Since: deb (Ubuntu 24.04 and Debian 13), rpm (built on Fedora 44, runs on 45), AppImage (built on Ubuntu 24.04; runs on Ubuntu 22.04 on its bundled glibc and on Fedora 45 on the host's). Arch (PKGBUILD, libghostty-vt built from source; the release tarball's checksum is filled in when tagged). Flatpak step 1 (manifest in flatpak/: every ssh on the host through flatpak-spawn, ~/.ssh and read-only host /etc granted, drafts in the app's runtime folder; verified: check, lint, Quick Check and the window, with the host's ssh and /etc/ssh). Flatpak step 2: the Test Terminal through a host helper (platform/host_pty_helper.py makes the PTY on the host and hands the master over a socket forwarded by flatpak-spawn; gtk/host_pty.py drives it; verified: passphrase login, jump host, window size, Stop leaves no host process). macOS (2026-12-01): .app and DMG for Apple silicon and Intel (PyInstaller, pinned Homebrew GTK, gtkghostty built into it; ad-hoc signed), smoke-tested on CI with Homebrew moved away. Windows (2026-12-02): installer (per-user NSIS) and portable zip (PyInstaller, gvsbuild GTK, gtkghostty's prebuilt zip pinned in scripts/fetch-gtk.py), smoke-tested on CI. Both are built on tags and manual runs; a push runs the tests. AUR package `sshtune`, published by CI on every tag. Translations (2026-12-02): de, es, fa, fr, pt, pt_BR, ru, zh_CN, complete; 198 strings per language reused from SSH Pilot's catalogues after an audit that found and fixed merge errors there ("Connected" translated as "Disconnected", "File not found" as "rbw not found", in several languages; a test now rejects a translation shared by unrelated strings); the system language followed on macOS and Windows; Persian laid out right to left. Next: the Flathub submission (git source, review); macOS and Windows on real machines (the first Cmd+Q in the macOS smoke test is ignored, the second quits: unexplained).

Copy SSH Pilot's gtkghostty bundling (vendored `subprojects/gtkghostty`, `update-gtkghostty.sh`, pin test, private libdir, Windows zip, macOS CI build; see [architecture](architecture.md#bundling-gtkghostty)). Linux packages first (deb, rpm, AppImage, Arch, and a portal-based Flatpak: see [architecture](architecture.md#flatpak-portals-first)), then Windows and macOS, each with gtkghostty loading. Translations ship with the messages module. Audit security and usability before release.

Source review fixes (2026-12-02, issues #10–#18): the answer cache keeps each port apart (#11); a connection test never starts when its jump hosts were not all checked, and follows a ProxyJump list as ssh does (#13); the trust check, `ssh -G` and the launch read one snapshot of every file the configuration reads (#12); allowed commands run only for an answer the user asks for, never in the background or to save, and a save OpenSSH could not check says so first (#15, #16); each save keeps the version it replaces, with Earlier Versions… to bring one back (#14); the whole Include graph is watched, new wildcard matches included (#17); the window is never narrower than its content, now 520 px (#10); a host the user pins stays whatever is navigated (#18).

## M5 — Differentiated release

Multiple unsaved drafts, combined overlay evaluation, known-host inventory, before/after effective-value diffs across hosts, change-impact analysis (#8). Persistent backups with restore are done (#14); a diff of a kept version against the file is not.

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
