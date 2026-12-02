# Architecture and extraction audit

Source snapshot: [SSH Pilot dev at 5ccca2b](https://github.com/mfat/sshpilot/commit/5ccca2b297efaa19abc9ec4f8e61d40695fe5840), 2026-11-27. Static audit, rechecked against SSH Pilot main on 2026-11-30; no extraction has been performed.

## Layout

```
sshtune/
  core/     no GTK: document, blocks, DraftEditor, draft evaluation, file graph, safe store, trust, trace parser
  gtk/      editor views, route strip, messages presenter (all wording)
  backend/  LocalBackend: get_text / save_text / evaluate_draft on worker threads
  console/  Quick Check runner, Test Terminal window, trace panel
  app.py    Adw.Application, open root, recent roots
```

`core` never imports GTK, and nothing imports `sshpilot`, connection models, vault, daemon or plugin modules; architecture tests pin both.

## Code reuse: copy once, no shared package

The code is copied once into sshtune and adapted there; SSH Pilot is not changed. Both projects are GPL-3.0 by the same author, so licensing does not block this; record the origin and commit in NOTICE. A shared package would tie each SSH Pilot release to an API that will change a lot during extraction. If sshtune's core settles, SSH Pilot may depend on it later, as a separately reviewed migration with parity tests.

| Source under src/sshpilot | Action |
| --- | --- |
| ssh_config_document.py, ssh_config_blocks.py | Copy as is: tokens, host declarations, lossless blocks, line maps. |
| advanced_config_model.py | Copy: DraftEditor, mutation rules, undo/redo. |
| core/ssh_config_draft.py | Copy: native `ssh -G` evaluation, SendEnv probes, Include mirroring, `write_draft_for_launch`, cancellation. Generalize DraftContext; drop `ssh_overrides`. |
| core/ssh_config_effective.py | Copy discovery/evaluation/provenance; drop SSH Pilot launch semantics and overrides. |
| advanced_config_fields.py, ssh_config_answer.py, ssh_option_list.py | Copy; replace `api.models.connections` and `connection_dialog_auth.canonical_keyword` with local equivalents. |
| advanced_config_{window,structured_view,effective_view,raw_view,sidebar,widgets,block_row}.py, route_strip.py, gtk/advanced_config_messages.py | Copy views. Remove the Settings ▸ SSH Options link (`show_preferences`, `override_source`), Flatpak SSH import and MainWindow entry points. |
| core/connections/ssh_config_store.py | Keep only atomic write, revisions, symlink, permission and backup handling (roughly 600 of ~1,700 lines); drop connection projections. |
| core/connections/ssh_config_loader.py | Keep graph discovery and revision computation; drop ConnectionRecord conversion. |
| platform/{paths,fs,process}.py, platform/windows/acl.py | Copy the parts the above use. |
| core/connections/repository.py, daemon, askpass, keyring | Not copied. |

About 13,000 lines in total. The window controller and the effective and structured views (about 4,300 lines) hold most of the app coupling.

## Backend seam

The window calls its client three times: `get_ssh_config_text`, `save_ssh_config_text`, `evaluate_ssh_config_draft`. `LocalBackend` implements those in-process: typed requests/results, structured error codes, a cancel token per request, and the existing rule that a newer evaluation supersedes an older one. Results are delivered on the GTK main loop.

Define typed document snapshots, revisions, file IDs, evaluation contexts, trust policy and cancellation. Inject executable discovery, a process runner (direct, or `flatpak-spawn --host` in the Flatpak), a file-access layer (direct, or document-portal paths mapped to host paths), system-config policy and platform helpers, so the core never tests for Flatpak itself. Keep OpenSSH-compatible user/system Include semantics even for arbitrary roots.

## Connection testing

Both forms launch from the snapshot they were checked against (`connection_test.check_and_prepare`): every file the configuration reads, includes and the system-wide file too, is read once into a private temporary folder, the commands it would run are checked in that copy, and `ssh -F <folder>/config` runs on it. A file changed on disk after the check is not what runs; one that cannot be copied as OpenSSH reads it stops the test with the reason.

- **Quick Check** runs `ssh -F … -vv -o BatchMode=yes -o ConnectTimeout=N host exit` as a subprocess (hidden console on Windows, process-group kill on cancel, as `_stop` does today) and feeds stderr to the trace parser.
- **Test Terminal** is a separate `Adw.Window` holding `GtkGhostty.Terminal`; `GtkGhostty.Pty.spawn` gives a POSIX PTY or ConPTY. `ssh -E log` moves only the first process's diagnostics: with a ProxyJump the hop's `ssh` (started with `-v`, without `-E`) writes into the terminal (measured, OpenSSH 10.2). So on POSIX the command is `/bin/sh -c 'log=$1; shift; exec "$@" 2>>"$log"' sshtune-test LOG ssh …` (arguments as positional parameters, nothing quoted into a shell line): every ssh's stderr goes to the log, and prompts (passphrase, password, one-time code, host key) still reach the terminal through `/dev/tty`. Windows has no `sh`: `-E` there, and hop diagnostics show in the terminal (unverified on Windows). The PTY's `exited` signal ends the session; the window then removes its folder. The trace panel follows the log as it grows.
- **Trace parser** (`core/trace.py`, pure): cuts the log into legs (each process prints `Authenticating to HOST:PORT as 'USER'` once), gives each leg resolve/connect/host key/login states, and the connection an outcome (ok, needs passphrase, needs password or code, host key unknown or changed, refused, not found, …), with the configuration lines applied. Unknown lines are kept. Fixtures: OpenSSH 8.9, 9.2, 10.2, 10.6 (`tests/fixtures/trace`, captured against the auth rig); Win32-OpenSSH and macOS still to capture.

No askpass is set (`SSH_ASKPASS` and `SSH_ASKPASS_REQUIRE` are removed from the child's environment), so OpenSSH prompts on the terminal. sshtune adds no option that weakens host-key checking.

## Bundling gtkghostty

[gtkghostty](https://github.com/mfat/gtkghostty) (LGPL-2.1-or-later; confirmed running on Linux, Windows and macOS) is bundled from its release tags exactly as SSH Pilot bundles it; copy the machinery, not just the idea:

- **One pinned release everywhere.** `subprojects/gtkghostty` holds the vendored source of a release tag (with `VENDORED`, `COPYING`, `NOTICE`), vendored rather than fetched so offline builders work. `scripts/update-gtkghostty.sh vX.Y.Z` replaces it and pins the Windows zip's checksum in `scripts/fetch-gtk.py` to the same tag; `--commit <sha>` vendors an untagged commit for trials. `tests/test_gtkghostty_pin.py` fails when the two disagree.
- **Linux:** meson option `gtkghostty` (auto) builds the vendored copy into a private `<libdir>/sshtune`, with libghostty-vt copied there under its soname; `scripts/build-gtkghostty.sh` does the same for the AppImage. The app loads the typelib and library through a `private_gi.py` equivalent, never from the system GI path. Fedora's spec needs `_missing_build_ids_terminate_build 0` for the Zig library.
- **Flatpak:** libghostty-vt built offline from the release and deps tarballs with the `org.freedesktop.Sdk.Extension.ziglang` SDK extension, then the app's meson build compiles gtkghostty into `/app/lib/sshtune`.
- **Windows:** `scripts/fetch-gtk.py` installs the checksummed `gtkghostty-<v>-gvsbuild-<v>-x64.zip` from gtkghostty's release (`gtkghostty-1.dll`, `ghostty-vt.dll`, the GtkGhostty-1 typelib, licences); the PyInstaller spec collects them and `verify_bundle.py` checks they are present.
- **macOS:** CI builds the vendored copy with `scripts/build-gtkghostty.sh` into the Homebrew prefix against the static libghostty-vt from Ghostty's XCFramework (no Zig), and the .app bundles it.

Every package includes gtkghostty. If its typelib still fails to load at run time (a broken install), Test Terminal is hidden and Quick Check remains; release gates require it to load in every shipped package.

## Platforms

| Platform | ssh | Package |
| --- | --- | --- |
| Linux | system ssh (Flatpak: the host's) | deb, rpm, AppImage, Arch, Flatpak |
| Windows | `%SystemRoot%\System32\OpenSSH\ssh.exe` | PyInstaller + gvsbuild GTK |
| macOS | `/usr/bin/ssh` | .app bundle, pinned GTK |

Known issues SSH Pilot already hit, carried here as tests: Windows remote/local backslash handling, Win32 `ssh -G` doubling backslashes and omitting compression, a Windows CI ssh rejecting mirrored Include lines, `ssh.exe` needing `SystemRoot` in its environment; macOS Homebrew GTK 4.24.0 dropping arrow keys.


## Flatpak: portals first

Static permissions stay minimal: no `--filesystem=home`, no `--filesystem=~/.ssh`, no `--share=network` (the network is the host ssh's). The one exception is `--talk-name=org.freedesktop.Flatpak`, because every `ssh` (evaluation, Quick Check, Test Terminal) must be the user's own and runs on the host through `flatpak-spawn --host`; this is stated in the Flathub submission.

| Need | Portal / mechanism |
| --- | --- |
| Open a config root or the SSH folder | File Chooser portal (`Gtk.FileDialog`, folder selection with hidden files shown). First run offers "Choose your SSH folder", starting at `~/.ssh`. |
| Keep access between runs | Document portal: folder grants are persistent; recent roots store the document path. |
| Includes outside a granted folder | Shown as "no access" with a Grant Access action (File Chooser again), never a static permission. |
| Paths given to host ssh | Host path from the `user.document-portal.host-path` xattr (or `Documents.GetHostPaths`); mirrored drafts spell Includes as host paths. |
| Draft and test folders | `$XDG_RUNTIME_DIR/app/$FLATPAK_ID` (private, and visible to the host; the sandbox's `/tmp` is not). |
| Saving | Through the document mount: temp file + rename in the granted folder. Verify mode 0600, symlink targets and rename on the FUSE mount before claiming safe saves there. |
| System file `/etc/ssh/ssh_config` and its Includes | No portal exists; read through the host (`flatpak-spawn --host cat`), read-only, no `host-etc` permission. |
| Key-file checks (exists, permissions) | Inside granted folders directly; elsewhere `stat` through the host, or "not checked". |
| Links, help, opening a file in another app | OpenURI portal (`Gtk.UriLauncher`, `Gtk.FileLauncher`). |
| Dark mode, accent colour, fonts | Settings portal (libadwaita reads it). |

Test Terminal under Flatpak: the sandbox cannot create a PTY the host can open (separate devpts), and a process cannot take over flatpak-spawn's controlling terminal. Use the model SSH Pilot's local terminal uses (Ptyxis's): a small host helper started with `flatpak-spawn --host --forward-fd` creates the PTY, sends the master back over the forwarded socket, runs `ssh` on the slave and waits. `GtkGhostty.Pty` only spawns, so sshtune drives the master itself (gtk/host_pty.py: a GLib watch → `feed_data()`, `input`/`reply` → write, `size-changed` → `TIOCSWINSZ`); the helper (platform/host_pty_helper.py, run with the host's python3) sends ssh's stderr to the trace log directly. Verified in the installed Flatpak: prompts, resize, a jump host, Stop (no host process left).

## Audit risks and acceptance

- P0 (fixed in M1): commands in saved files. SSH Pilot treats `Match exec` commands already in the saved file as trusted (`new_exec_commands` only gates new ones). For sshtune a saved file is not trusted: trust is per root, recorded locally, and covers the whole evaluation graph including system files. No evaluation, prefetch, Quick Check or Test Terminal runs a configuration command before the root is trusted; probes must not run a command twice concurrently. Test command side effects and consent boundaries.
- P0 (fixed in M0): store reads still use `Path.read_text`, which normalizes CRLF before parsing. Read bytes (or `newline=''`) and test BOM, mixed endings and a missing final newline end to end. The fix is also owed to SSH Pilot.
- P1 (fixed in M1–M2: unknown and incomplete sources are said, inferred ones marked): provenance walks may silently omit sources or label unknown winners applied; return uncertainty and test conditional Includes, multipass matching and probe interference.
- P1: only one active draft; extend single-file mirroring to multi-file overlays. Define save failure and recovery semantics; do not promise atomic multi-file commits.
- P1: pattern candidates come from active blocks and generated samples; inventory all reachable literal hosts plus explicit test targets; never imply exhaustive wildcard coverage.
- P1 (fixed in M2: a typed `[user@]host[:port]` stays until a block is picked): evaluation target falls back to the selected block; separate inspection context from selection.
- P1: cache keys must account for workspace dependency revisions, executable/options and trust state; cancel and invalidate stale answers.
- P1: test folders hold a copy of the configuration; create them private (ACL on Windows), remove them on window close and on next start.

## Tests to migrate

tests/test_advanced_config_no_damage.py, tests/test_advanced_config_model.py, tests/test_ssh_config_blocks.py, tests/test_ssh_config_document.py, tests/core/test_ssh_config_draft.py, tests/test_gui_advanced_config.py, tests/core/test_ssh_config_text_editor.py and tests/test_parser_matches_ssh_g.py (split app-specific integration tests from shared contract tests).

Source citations: [window](https://github.com/mfat/sshpilot/blob/5ccca2b297efaa19abc9ec4f8e61d40695fe5840/src/sshpilot/advanced_config_window.py), [draft evaluator](https://github.com/mfat/sshpilot/blob/5ccca2b297efaa19abc9ec4f8e61d40695fe5840/src/sshpilot/core/ssh_config_draft.py), [store](https://github.com/mfat/sshpilot/blob/5ccca2b297efaa19abc9ec4f8e61d40695fe5840/src/sshpilot/core/connections/ssh_config_store.py), [repository](https://github.com/mfat/sshpilot/blob/5ccca2b297efaa19abc9ec4f8e61d40695fe5840/src/sshpilot/core/connections/repository.py).

## Decisions

Agreed 2026-11-30: copy the code once (no shared package); the Flatpak uses the host's ssh and portals for everything else; gtkghostty is bundled on every platform, and Test Terminal is hidden only if it fails to load.

## Open decisions

- Package names and versioning, workspace file permissions, trust-policy UX.
- Whether SSH Pilot later depends on sshtune's core (not before sshtune's core is stable).
