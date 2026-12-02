#!/bin/sh
# Before anything is built for a release (.github/workflows/release.yml):
# the version is the same everywhere, its tag does not exist yet, and its
# release notes are written. Prints "sha=<commit>" for the workflow; all
# else goes to stderr. Run it locally before starting a release:
#
#   scripts/check-release.sh 0.2.1
set -eu
VERSION=${1:?usage: scripts/check-release.sh VERSION}
VERSION=${VERSION#v}
cd "$(dirname "$0")/.."
fail=0
check() {   # file, what it says, what it should say
    if [ "$2" != "$3" ]; then
        echo "$1: version '$2', expected '$3'" >&2
        fail=1
    fi
}
check pyproject.toml "$(sed -n 's/^version = "\(.*\)"$/\1/p' pyproject.toml)" "$VERSION"
check meson.build "$(sed -n "s/^  version: '\([^']*\)'.*/\1/p" meson.build)" "$VERSION"
check src/sshtune/__init__.py "$(sed -n 's/^__version__ = "\(.*\)"$/\1/p' src/sshtune/__init__.py)" "$VERSION"
check debian/changelog "$(sed -n '1s/^sshtune (\([^)]*\)).*/\1/p' debian/changelog)" "$VERSION-1"
check packaging/fedora/rpm.spec "$(sed -n 's/^Version:.*%{!?version:\([^}]*\)}.*/\1/p' packaging/fedora/rpm.spec)" "$VERSION"
grep -q "^\* .* - $VERSION-1$" packaging/fedora/rpm.spec \
    || { echo "packaging/fedora/rpm.spec: no %changelog entry for $VERSION-1" >&2; fail=1; }
grep -q "<release version=\"$VERSION\"" data/io.github.mfat.sshtune.metainfo.xml.in \
    || { echo "metainfo: no <release> for $VERSION" >&2; fail=1; }
[ -s "docs/releases/$VERSION.md" ] \
    || { echo "docs/releases/$VERSION.md: the release notes are missing" >&2; fail=1; }
if git rev-parse -q --verify "refs/tags/v$VERSION" >/dev/null \
   || git ls-remote --exit-code --tags origin "refs/tags/v$VERSION" >/dev/null 2>&1; then
    echo "tag v$VERSION exists already" >&2
    fail=1
fi
[ "$fail" = 0 ] || exit 1
echo "Ready to release $VERSION from $(git rev-parse --short HEAD)." >&2
echo "sha=$(git rev-parse HEAD)"
