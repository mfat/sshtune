# Releasing

A version is released only by the **Release** workflow
(`.github/workflows/release.yml`). It builds every package from one commit
and makes the tag, the GitHub release and the AUR update only once the
tests and every build have succeeded. Nothing builds on a pushed tag, and
no tag is pushed by hand.

1. On main, set the version everywhere: `pyproject.toml`, `meson.build`,
   `src/sshtune/__init__.py`, `debian/changelog` (`X.Y.Z-1`),
   `packaging/fedora/rpm.spec` (the default `Version` and a `%changelog`
   entry), and a `<release>` in `data/io.github.mfat.sshtune.metainfo.xml.in`
   (`type="development"` for a pre-release, `type="stable"` otherwise).
2. Write the release notes in `docs/releases/X.Y.Z.md`.
3. Check: `scripts/check-release.sh X.Y.Z`. Commit and push.
4. Actions > Release > Run workflow, with the version (and *pre-release*
   ticked for a development release).

The workflow runs the same check, then the tests and the deb, rpm,
AppImage, macOS and Windows builds in parallel. Only if all of them pass
does it tag the commit `vX.Y.Z`, create the release with the nine
packages, and publish the AUR package (which pins the tag's tarball and
commits the PKGBUILD to main). A failure leaves nothing behind: fix it on
main and run the workflow again.
