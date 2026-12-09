from __future__ import annotations

import pytest

from use_jev import kstack_config


def _write_env_file(path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def test_env_var_wins_over_file(isolated_kstack_config, monkeypatch):
    _write_env_file(isolated_kstack_config, "KSTACK_MAIN_HOST=from-file\n")
    monkeypatch.setenv("KSTACK_MAIN_HOST", "from-env")
    assert kstack_config.require_setting("KSTACK_MAIN_HOST") == "from-env"


def test_file_used_when_env_unset(isolated_kstack_config):
    _write_env_file(isolated_kstack_config, "KSTACK_MAIN_HOST=from-file\n")
    assert kstack_config.require_setting("KSTACK_MAIN_HOST") == "from-file"


def test_empty_env_var_falls_back_to_file(isolated_kstack_config, monkeypatch):
    _write_env_file(isolated_kstack_config, "KSTACK_MAIN_HOST=from-file\n")
    monkeypatch.setenv("KSTACK_MAIN_HOST", "   ")
    assert kstack_config.require_setting("KSTACK_MAIN_HOST") == "from-file"


def test_file_parsing_comments_blanks_and_quotes(isolated_kstack_config):
    _write_env_file(
        isolated_kstack_config,
        "# kstack settings\n"
        "\n"
        "OTHER=x\n"
        'KSTACK_MAIN_HOST="quoted-host"\n'
        "  # indented comment\n",
    )
    assert kstack_config.require_setting("KSTACK_MAIN_HOST") == "quoted-host"


@pytest.mark.parametrize("raw, expected", [("'single'", "single"), ('"double"', "double"), ("bare", "bare")])
def test_file_strips_matching_quotes_only(isolated_kstack_config, raw, expected):
    _write_env_file(isolated_kstack_config, f"KSTACK_MAIN_HOST={raw}\n")
    assert kstack_config.require_setting("KSTACK_MAIN_HOST") == expected


def test_value_may_contain_equals_sign(isolated_kstack_config):
    _write_env_file(isolated_kstack_config, "KSTACK_MAIN_HOST=a=b\n")
    assert kstack_config.require_setting("KSTACK_MAIN_HOST") == "a=b"


def test_missing_key_raises_clear_error_naming_key_and_file(isolated_kstack_config):
    with pytest.raises(kstack_config.ConfigError) as excinfo:
        kstack_config.require_setting("KSTACK_MAIN_HOST")
    message = str(excinfo.value)
    assert "KSTACK_MAIN_HOST" in message
    assert str(isolated_kstack_config) in message


def test_missing_key_in_existing_file_raises(isolated_kstack_config):
    _write_env_file(isolated_kstack_config, "OTHER=x\n")
    with pytest.raises(kstack_config.ConfigError, match="KSTACK_MAIN_HOST"):
        kstack_config.require_setting("KSTACK_MAIN_HOST")


def test_config_path_follows_xdg_config_home(isolated_kstack_config):
    assert kstack_config.config_file_path() == isolated_kstack_config


def test_config_path_defaults_to_home_config(monkeypatch, tmp_path):
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    assert kstack_config.config_file_path() == tmp_path / ".config" / "kstack" / "env"
