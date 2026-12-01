"""The catalogues are complete and in step with the code
(scripts/update-translations.sh fixes most failures here)."""
from __future__ import annotations

import gettext
import re
from pathlib import Path

import polib
import pytest

from sshtune import i18n

ROOT = Path(__file__).resolve().parents[1]
PO = ROOT / "po"
LANGS = (PO / "LINGUAS").read_text(encoding="utf-8").split()
PLACEHOLDER = re.compile(r"\{[a-z_]+\}")


def test_the_languages():
    assert LANGS == ["de", "es", "fa", "fr", "pt", "pt_BR", "ru", "zh_CN"]


@pytest.mark.parametrize("lang", LANGS)
def test_every_string_is_translated(lang):
    po = polib.pofile(str(PO / f"{lang}.po"))
    assert not po.untranslated_entries(), [e.msgid for e in po.untranslated_entries()][:5]
    assert not po.fuzzy_entries(), [e.msgid for e in po.fuzzy_entries()][:5]
    assert not po.obsolete_entries()


@pytest.mark.parametrize("lang", LANGS)
def test_placeholders_and_line_breaks_survive(lang):
    for entry in polib.pofile(str(PO / f"{lang}.po")).translated_entries():
        pairs = ([(entry.msgid_plural if "{count}" in t else entry.msgid, t)
                  for t in entry.msgstr_plural.values()]
                 if entry.msgid_plural else [(entry.msgid, entry.msgstr)])
        for source, text in pairs:
            assert sorted(PLACEHOLDER.findall(source)) == sorted(PLACEHOLDER.findall(text)), (source, text)
            assert source.count("\n") == text.count("\n"), (source, text)


@pytest.mark.parametrize("lang", LANGS)
def test_the_compiled_catalogue_matches(lang):
    """src/sshtune/locale is what checkouts and the macOS and Windows
    bundles read: it must be compiled from the current .po."""
    mo = ROOT / "src" / "sshtune" / "locale" / lang / "LC_MESSAGES" / "sshtune.mo"
    with open(mo, "rb") as handle:
        compiled = gettext.GNUTranslations(handle)
    for entry in polib.pofile(str(PO / f"{lang}.po")).translated_entries():
        if entry.msgid_plural:
            for n, text in entry.msgstr_plural.items():
                assert compiled._catalog[(entry.msgid, n)] == text, entry.msgid
        else:
            assert compiled.gettext(entry.msgid) == entry.msgstr, entry.msgid


def test_every_file_with_text_is_extracted():
    listed = set((PO / "POTFILES").read_text(encoding="utf-8").split())
    calls = re.compile(r"\b(?:_|ngettext|N_)\(")
    missing = [path.relative_to(ROOT).as_posix() for path in (ROOT / "src" / "sshtune").rglob("*.py")
               if calls.search(path.read_text(encoding="utf-8")) and path.relative_to(ROOT).as_posix() not in listed]
    assert not missing


@pytest.mark.parametrize("tag, code", [
    ("de-DE", "de_DE"), ("pt-BR", "pt_BR"), ("zh-Hans-CN", "zh_CN"), ("zh-Hans", "zh_CN"),
    ("zh-Hant", "zh_TW"), ("fa-IR", "fa_IR"), ("en", "en"), ("es-419", "es_419"),
    ("de_DE", "de_DE"),
])
def test_system_language_tags(tag, code):
    assert i18n.gettext_code(tag) == code


def test_right_to_left():
    assert i18n.is_rtl("fa_IR.UTF-8") and i18n.is_rtl("fa")
    assert not i18n.is_rtl("fr_FR") and not i18n.is_rtl("")


#: Different English for one meaning, which a language may well say alike.
_SYNONYMS = [{"Shadowed", "No effect"}, {"Close", "Dismiss"}, {"Take Back", "Remove"},
             {"Cancel", "Undo"}, {"Effective Value", "Effective"}]


def _same(a: str, b: str) -> bool:
    norm = lambda s: s.lower().removeprefix("the ").rstrip("s")  # noqa: E731
    return norm(a) == norm(b) or any({a, b} <= group for group in _SYNONYMS)


@pytest.mark.parametrize("lang", LANGS)
def test_no_translation_borrowed_from_another_string(lang):
    """A merge that guesses copies another string's translation: SSH Pilot's
    catalogues had "Connected" as "Disconnected" and "File not found" as "rbw
    not found" in several languages (fixed here)."""
    by_text = {}
    for entry in polib.pofile(str(PO / f"{lang}.po")).translated_entries():
        if entry.msgstr:
            by_text.setdefault(entry.msgstr, []).append(entry.msgid)
    for text, ids in by_text.items():
        assert all(_same(ids[0], other) for other in ids[1:]), (ids, text)
