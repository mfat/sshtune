# sshtune

**Understand your SSH configuration.**

sshtune is a standalone desktop application for editing, inspecting, testing and troubleshooting OpenSSH client configuration files. It builds on the advanced configuration editor developed in [SSH Pilot](https://github.com/mfat/sshpilot).

<img width="1473" height="1100" alt="Screenshot" src="https://github.com/user-attachments/assets/f3028986-eab3-4c92-adfc-1fd30d1256c3" />


## Goals

- Edit native OpenSSH configurations without converting them to a proprietary format.
- Inspect effective configuration for explicit host and user targets, including unsaved changes.
- Explain matching rules, directive precedence, defaults and source locations, with uncertainty clearly identified.
- Test a draft against a real server, saved or not: a quick non-interactive check, or a separate terminal window running your own `ssh`, with a trace of what the connection did.
- Navigate included files and preview the impact of changes across known hosts and test targets.
- Protect existing files through lossless editing, revision checks, safe writes and backups.
- Keep processing local and support untrusted configuration files safely.

## Status

Milestone M2 (standalone app) done: open any configuration, see what ssh resolves for `user@host:port`, find problems ssh would complain about, and keep commands (`Match exec`) from running until you allow them. Connection testing works on Linux, macOS and Windows: Quick Check, and a Test Terminal with a trace of what the connection did. macOS and Windows builds come with the next release. See the [roadmap](docs/roadmap.md).

## Requirements

| | Minimum |
| --- | --- |
| Python | 3.12 |
| PyGObject | 3.48 |
| GTK | 4.14 |
| libadwaita | 1.5 |
| OpenSSH client (`ssh`) | 9.6 |
| GtkSourceView 5 | optional: highlighting in the Raw view |
| gtkghostty + libghostty-vt | optional: the Test Terminal (bundled in the packages) |

These are the versions of the oldest system tested, Ubuntu 24.04. The connection trace was also checked against OpenSSH 8.9 and 9.2 logs, macOS's ssh (9.9p2) and Win32-OpenSSH (9.5p2).

Tested systems (packages installed, app started, a configuration evaluated):

- Ubuntu 24.04 LTS (deb)
- Debian 13 (the same deb)
- Fedora 44 and 45 (rpm built on 44)
- Arch Linux (AUR package [`sshtune`](https://aur.archlinux.org/packages/sshtune), built from source with Zig 0.17)
- AppImage: built on Ubuntu 24.04, runs on Ubuntu 22.04 (on its bundled glibc) and Fedora 45

- macOS 15, Apple silicon and Intel (.app in a DMG, with its own GTK; macOS 14 or later): on GitHub's macOS runners, also without Homebrew
- Windows Server 2025 (installer and portable zip, with their own GTK; the system's OpenSSH): on GitHub's Windows runner

Any Linux with the versions above should work. The macOS and Windows builds are tested in CI, not yet on people's own machines.

## Translations

German, Spanish, Persian, French, Portuguese, Brazilian Portuguese, Russian and Simplified Chinese (`po/`). sshtune follows the system language, on macOS and Windows too. After changing text, run `scripts/update-translations.sh`, translate what it reports as untranslated in `po/*.po`, and run it again; `tests/test_translations.py` fails while a catalogue is behind.

## Running from source

See [Requirements](#requirements).

```sh
scripts/run-dev.sh path/to/config                     # default: ~/.ssh/config; uses a local gtkghostty build
PYTHONPATH=src python3 -m sshtune check web           # headless: what ssh resolves for "web"
PYTHONPATH=src python3 -m sshtune lint                # headless: problems ssh would complain about
python3 -m pytest tests
scripts/run-gui-tests.sh                              # real-GTK tests on a private Xvfb
```

## Development approach

The configuration engine and GTK4/libadwaita editor are copied once from SSH Pilot's Advanced Configuration and adapted here; the app runs in-process and does not require SSH Pilot or its daemon. Connection tests use the bundled [gtkghostty](https://github.com/mfat/gtkghostty) terminal widget. Linux ships first; Windows and macOS follow, each claimed once tested.

## Building

```sh
meson setup build --prefix=/usr     # libghostty-vt via pkg-config enables the Test Terminal
ninja -C build && meson test -C build && meson install -C build
```

gtkghostty (the Test Terminal) is vendored in `subprojects/gtkghostty` and installed privately in `<libdir>/sshtune`; `-Dgtkghostty=disabled` builds without it.

## Planning

- [Product specification](docs/product.md)
- [Architecture and extraction audit](docs/architecture.md)
- [Development roadmap and release gates](docs/roadmap.md)

The product scope and architecture are proposals until validated by implementation. Saved connections, credential storage, SFTP and session management are out of scope; the test terminal is a test console, not a session manager.
