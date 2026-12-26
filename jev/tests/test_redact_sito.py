"""redact.py with sito in front of its own patterns, with a broken sito, and with none."""

import json
import logging
import os
import re
from pathlib import Path

import pytest

from jev_gate import redact as module
from jev_gate.redact import MASK, redact, redact_data

ROOT = Path(__file__).resolve().parents[2]
# Assembled at runtime so secret scanners don't flag the fixtures.
UNSHAPED = "q7Zr" + "K2mW9xTb" + "4LpVn8Yc"
HOMELAB = "tmx_" + "0123456789abcdef" * 2
MASKED = "[secret" + "-1a2b]"


def fake_sito(tmp_path, monkeypatch, body):
    program = tmp_path / "sito"
    program.write_text("#!/bin/sh\n" + body)
    program.chmod(0o755)
    monkeypatch.setattr(module, "_find_sito", lambda: str(program))


def test_sito_goes_first_and_the_patterns_after_it(tmp_path, monkeypatch):
    fake_sito(tmp_path, monkeypatch, f"sed 's/{UNSHAPED}/{MASKED}/g'\n")
    assert redact(f"deploy with {UNSHAPED} and {HOMELAB}") == f"deploy with {MASKED} and {MASK}"


@pytest.mark.parametrize("text", [
    f"API_TOKEN={MASKED} make push",
    f"password: '{MASKED}'",
    "X-Api-Key: [secret]",
    f"tool --token {MASKED} run",
    f"psql postgres://app:{MASKED}@db/x",
])
def test_the_patterns_keep_what_sito_has_written(text):
    assert redact(text) == text


@pytest.mark.parametrize("body", ["exit 3\n", "echo half; exit 1\n", "sleep 5\n"])
def test_a_broken_sito_leaves_the_patterns(tmp_path, monkeypatch, caplog, body):
    monkeypatch.setattr(module, "SITO_TIMEOUT", 0.3)
    fake_sito(tmp_path, monkeypatch, body)
    with caplog.at_level(logging.WARNING):
        assert redact(f"use {HOMELAB} now") == f"use {MASK} now"
        assert redact_data({"cmd": f"use {HOMELAB} now"}) == {"cmd": f"use {MASK} now"}
    assert len(caplog.records) == 1
    assert HOMELAB not in caplog.text


def test_data_goes_through_the_hook_of_sito(tmp_path, monkeypatch):
    answer = {"hookSpecificOutput": {"updatedToolOutput": {"password": MASKED, "n": 7, "cmd": HOMELAB}}}
    fake_sito(tmp_path, monkeypatch, f"[ \"$1\" = hook ] && cat >/dev/null && echo '{json.dumps(answer)}'\n")
    assert redact_data({"password": "kitten", "n": 7, "cmd": HOMELAB}) == {
        "password": MASKED, "n": 7, "cmd": MASK}


@pytest.mark.parametrize("answer", ["", "not json", "{}", "[]"])
def test_data_stays_when_the_hook_says_nothing_useful(tmp_path, monkeypatch, answer):
    fake_sito(tmp_path, monkeypatch, f"cat >/dev/null; printf '%s' '{answer}'\n")
    state = {"files": ["a.py", None, 1.5, True], "nested": {"text": "npm test"}}
    assert redact_data(state) == state


def test_data_stays_valid_when_a_pattern_meets_a_quote():
    # As one text, the pattern for `--token` took the closing quote with it.
    assert redact_data({"cmd": "tool --token abc", "next": "x"}) == {"cmd": f"tool --token {MASK}", "next": "x"}


def test_sito_is_found_without_a_path(tmp_path, monkeypatch, real_find_sito):
    monkeypatch.setenv("PATH", "/nowhere")
    monkeypatch.setenv("HOME", str(tmp_path))
    assert real_find_sito() is None
    program = tmp_path / ".local" / "bin" / "sito"
    program.parent.mkdir(parents=True)
    program.write_text("#!/bin/sh\n")
    program.chmod(0o755)
    assert real_find_sito() == str(program)


@pytest.fixture()
def real_sito(monkeypatch, real_find_sito):
    if real_find_sito() is None:
        # CI installs it, so there it must not go unnoticed.
        assert not os.environ.get("CI"), "sito is not installed, see scripts/install-sito.sh"
        pytest.skip("sito is not installed")
    monkeypatch.setattr(module, "_find_sito", real_find_sito)


def test_the_real_sito_finds_what_no_pattern_knows(real_sito):
    text = f"deploy it with the key {UNSHAPED} to db.example.net"
    assert UNSHAPED in module._patterns(text)
    once = redact(text)
    assert UNSHAPED not in once and "[secret" in once
    assert redact(once) == once
    assert redact("git status && npm test") == "git status && npm test"


def test_the_real_sito_knows_where_commands_expect_a_password(real_sito):
    word = "kw7tz" + "4mn"
    for command in (f"curl -u kamil:{word} x", f"sshpass -p {word} ssh x", f"mysql -p{word} x", f"redis-cli -a {word} x"):
        assert word in module._patterns(command)
        assert word not in redact(command)
    assert redact("docker run -p 8080:80 nginx") == "docker run -p 8080:80 nginx"


def test_the_real_sito_masks_inside_data(real_sito):
    state = {"env": {"DB_PASSWORD": "kitten-7-moon", "PORT": 5432}, "log": [f"key {UNSHAPED}", HOMELAB]}
    masked = redact_data(state)
    assert "kitten-7-moon" not in json.dumps(masked) and UNSHAPED not in json.dumps(masked)
    assert masked["env"]["PORT"] == 5432 and HOMELAB not in masked["log"][1]


def test_both_copies_are_the_same():
    copy = ROOT / "packages" / "use-jev" / "src" / "use_jev" / "redact.py"
    assert copy.read_text() == Path(module.__file__).read_text()


def test_the_image_and_the_installer_pin_the_same_sito():
    installer = (ROOT / "scripts" / "install-sito.sh").read_text()
    image = (ROOT / "packages" / "use-jev" / "Dockerfile").read_text()
    version = re.search(r"^version=(\S+)$", installer, re.M).group(1)
    assert set(re.findall(r"/download/v([^/]+)/", image)) == {version}
    sums = dict(re.findall(r"target=(\S+)\n\s+sum=(\S+)", installer))
    pinned = re.findall(r"sha256:(\w+) \\\n\s+\S+/sito-(\S+)\.tar\.gz ", image)
    assert len(pinned) == 2 and all(sums[target] == found for found, target in pinned)
