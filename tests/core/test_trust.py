"""Trust in a configuration's commands: per root, word for word, kept."""
from __future__ import annotations

import os

import pytest

from sshtune.core.trust import TrustStore


def test_trust_is_per_root_and_word_for_word(tmp_path):
    store = TrustStore(tmp_path / "trust.json")
    a, b = tmp_path / "a" / "config", tmp_path / "b" / "config"
    store.trust(a, ["probe-vpn"])
    assert store.trusted(a) == ("probe-vpn",)
    assert store.trusted(b) == ()
    assert "probe-vpn " not in store.trusted(a)


def test_trust_survives_a_new_store_and_can_be_withdrawn(tmp_path):
    path = tmp_path / "trust.json"
    root = tmp_path / "config"
    TrustStore(path).trust(root, ["one", "two"])
    again = TrustStore(path)
    assert again.trusted(root) == ("one", "two")
    again.forget(root, ["one"])
    assert TrustStore(path).trusted(root) == ("two",)
    again.forget(root)
    assert TrustStore(path).trusted(root) == ()


def test_a_link_to_a_root_shares_its_trust(tmp_path):
    store = TrustStore(tmp_path / "trust.json")
    real = tmp_path / "dotfiles" / "ssh_config"
    real.parent.mkdir()
    real.write_text("")
    link = tmp_path / "config"
    link.symlink_to(real)
    store.trust(link, ["x"])
    assert store.trusted(real) == ("x",)


def test_an_unreadable_trust_file_trusts_nothing(tmp_path):
    path = tmp_path / "trust.json"
    path.write_text("{not json")
    assert TrustStore(path).trusted(tmp_path / "config") == ()


@pytest.mark.skipif(os.name == "nt", reason="POSIX modes")
def test_the_trust_file_is_private(tmp_path):
    path = tmp_path / "trust.json"
    TrustStore(path).trust(tmp_path / "config", ["x"])
    assert os.stat(path).st_mode & 0o077 == 0
