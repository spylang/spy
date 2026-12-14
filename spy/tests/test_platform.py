import os
import sys

import pytest

from spy import platform


def test_user_cache_dir_linux(monkeypatch, tmpdir):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmpdir))
    assert platform.user_cache_dir("spy") == os.path.join(str(tmpdir), "spy")


def test_user_cache_dir_linux_default(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.delenv("XDG_CACHE_HOME", raising=False)
    expected = os.path.join(os.path.expanduser("~"), ".cache", "spy")
    assert platform.user_cache_dir("spy") == expected


def test_user_cache_dir_linux_relative_xdg_ignored(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setenv("XDG_CACHE_HOME", "relative/path")
    expected = os.path.join(os.path.expanduser("~"), ".cache", "spy")
    assert platform.user_cache_dir("spy") == expected


def test_user_cache_dir_macos(monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    expected = os.path.join(os.path.expanduser("~"), "Library", "Caches", "spy")
    assert platform.user_cache_dir("spy") == expected


def test_user_cache_dir_windows(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setenv("LOCALAPPDATA", os.path.join("C:", "Users", "me", "Local"))
    expected = os.path.join("C:", "Users", "me", "Local", "spy", "Cache")
    assert platform.user_cache_dir("spy") == expected
