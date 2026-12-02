# Releasing

A version is released only by the **Release** workflow
(`.github/workflows/release.yml`). It builds every package from one commit
and makes a draft release with all of them only once the tests and every
build have succeeded. Publishing the draft makes the tag and updates the
AUR. Nothing builds on a pushed tag, and no tag is pushed by hand.

1. On main, set the version everywhere: `pyproject.toml`, `meson.build`,
   `src/sshtune/__init__.py`, `debian/changelog` (`X.Y.Z-1`),
   `packaging/fedora/rpm.spec` (the default `Version` and a `%changelog`
   entry), and a `<release>` in `data/io.github.mfat.sshtune.metainfo.xml.in`
   (`type="development"` for a pre-release, `type="stable"` otherwise).
2. Write the release notes in `docs/releases/X.Y.Z.md`.
3. Check: `scripts/check-release.sh X.Y.Z`. Commit and push.
4. Actions > Release > Run workflow, with the version (and *pre-release*
   ticked for a development release).

5. When it succeeds, publish the draft: `gh release edit vX.Y.Z
   --draft=false`, or Publish on its GitHub page. That makes the tag
   `vX.Y.Z` at the commit that was built, and the AUR workflow then pins
   the tag's tarball, commits the PKGBUILD to main and publishes it.

The workflow runs the same check, then the tests and the deb, rpm,
AppImage, macOS and Windows builds in parallel. Only if all of them pass
does it draft the release, with the nine packages. If one job fails (a
slow runner, a flaky test), use **Re-run failed jobs** on the run: the
jobs that passed keep their packages. A failure that needs a fix leaves
nothing behind: fix it on main and run the workflow again.

A person publishes, not the workflow: GitHub's workflow token may not
create a tag on a commit that changes `.github/workflows`, and cannot be
given that right.
