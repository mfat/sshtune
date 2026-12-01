#!/bin/sh
# Bring the translations up to date after text changed.
#
#   scripts/update-translations.sh
#
# 1. Regenerates po/sshtune.pot from the files in po/POTFILES (the meson
#    target, so the same keywords and the desktop/metainfo rules apply; the
#    template is not committed).
# 2. Merges it into every catalogue in po/LINGUAS. New or changed strings
#    come back untranslated (no fuzzy guesses): translate them in the .po
#    files, then run this again.
# 3. Compiles each catalogue to src/sshtune/locale/<lang>/LC_MESSAGES/
#    sshtune.mo, which checkouts and the macOS and Windows bundles use (an
#    installed Linux package compiles its own from po/). Commit them.
#
# tests/test_translations.py fails while a catalogue is behind.
set -eu
root=$(cd "$(dirname "$0")/.." && pwd)
build=$(mktemp -d)
trap 'rm -rf "$build"' EXIT

meson setup "$build" "$root" -Dgtkghostty=disabled >/dev/null
meson compile -C "$build" sshtune-pot >/dev/null
for lang in $(cat "$root/po/LINGUAS"); do
    msgmerge --quiet --update --backup=none --no-fuzzy-matching --no-wrap \
        "$root/po/$lang.po" "$root/po/sshtune.pot"
    msgattrib --no-obsolete --no-wrap -o "$root/po/$lang.po" "$root/po/$lang.po"
    out="$root/src/sshtune/locale/$lang/LC_MESSAGES"
    mkdir -p "$out"
    msgfmt --check -o "$out/sshtune.mo" "$root/po/$lang.po"
    printf '%s: %s\n' "$lang" "$(msgfmt --statistics -o /dev/null "$root/po/$lang.po" 2>&1)"
done
