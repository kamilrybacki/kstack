from __future__ import annotations

import pytest

from use_jev import client


class FakeJev:
    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.handler = None

    def __call__(self, state, questions, *, model=None, timeout=10.0):
        self.calls.append({"state": state, "questions": questions, "model": model, "timeout": timeout})
        if self.handler is not None:
            return self.handler(state, questions)
        return {}


@pytest.fixture()
def fake_jev(monkeypatch) -> FakeJev:
    fake = FakeJev()
    monkeypatch.setattr(client, "ask", fake)
    return fake
