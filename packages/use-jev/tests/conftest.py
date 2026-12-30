from __future__ import annotations

import pytest

from use_jev import client, redact

TEST_MAIN_HOST = "main-host"
_REAL_FIND_SITO = redact._find_sito


class FakeJev:
    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.handler = None

    def __call__(self, state, questions, *, model=None, timeout=10.0):
        self.calls.append({"state": state, "questions": questions, "model": model, "timeout": timeout})
        if self.handler is not None:
            return self.handler(state, questions)
        return {}


@pytest.fixture(autouse=True)
def no_sito(monkeypatch):
    """Tests must not depend on whether this machine has sito."""
    monkeypatch.setattr(redact, "_find_sito", lambda: None)
    monkeypatch.setattr(redact, "_told", set())


@pytest.fixture()
def real_find_sito():
    return _REAL_FIND_SITO


@pytest.fixture(autouse=True)
def isolated_kstack_config(tmp_path, monkeypatch):
    """Never read the real ~/.config: point XDG at an empty tmp dir and clear the env var."""
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    monkeypatch.delenv("KSTACK_MAIN_HOST", raising=False)
    return tmp_path / "xdg" / "kstack" / "env"


@pytest.fixture()
def main_host(monkeypatch) -> str:
    monkeypatch.setenv("KSTACK_MAIN_HOST", TEST_MAIN_HOST)
    return TEST_MAIN_HOST


@pytest.fixture()
def fake_jev(monkeypatch) -> FakeJev:
    fake = FakeJev()
    monkeypatch.setattr(client, "ask", fake)
    return fake
