# sshtune

**Understand your SSH configuration.**

sshtune is a planned standalone desktop application for editing, inspecting, analyzing and troubleshooting OpenSSH client configuration files. It builds on the advanced configuration editor developed in [SSH Pilot](https://github.com/mfat/sshpilot).

## Goals

- Edit native OpenSSH configurations without converting them to a proprietary format.
- Inspect effective configuration for explicit host and user targets, including unsaved changes.
- Explain matching rules, directive precedence, defaults and source locations, with uncertainty clearly identified.
- Navigate included files and preview the impact of changes across known hosts and test targets.
- Protect existing files through lossless editing, revision checks, safe writes and backups.
- Keep processing local and support untrusted configuration files safely.

## Status

Pre-development planning. No standalone executable is available yet.

## Development approach

Reuse the SSH Pilot configuration engine and GTK4/libadwaita editor through shared packages rather than fork the entire client. The standalone application will use an in-process backend and will not require SSH Pilot or its daemon. Linux is the initial target; macOS and Windows are subsequent targets, subject to platform testing.

## Planning

- [Product specification](docs/product.md)
- [Architecture and extraction audit](docs/architecture.md)
- [Development roadmap and release gates](docs/roadmap.md)

The product scope and architecture are proposals until validated by implementation. SSH terminal sessions, SFTP and session management are outside the initial scope.
