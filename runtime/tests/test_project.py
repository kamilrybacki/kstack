import json
from unittest.mock import patch

import pytest

from kstack.live import validate_paths, verdict
from kstack.project import check, discover, syntax


def test_detect_no_script_execution(tmp_path):
    (tmp_path / "package.json").write_text(
        json.dumps(
            {
                "devDependencies": {"typescript": "1", "vitest": "2"},
                "scripts": {"lint": "eslint . && exit 1"},
            }
        )
    )
    (tmp_path / ".prettierrc").touch()
    plan = discover(tmp_path)
    assert plan["checks"] == ["syntax", "vitest", "eslint", "prettier"]
    assert plan["missing"] == ["typescript", "vitest", "eslint", "prettier"]


def test_py(tmp_path):
    (tmp_path / "pyproject.toml").touch()
    assert discover(tmp_path)["checks"] == ["syntax"]


def test_path_escape(tmp_path):
    with pytest.raises(ValueError):
        validate_paths(tmp_path, ["src/../file.ts", "src/file.test.ts"])


def test_wrong_review():
    r = {
        "modelUsage": {"claude-sonnet-5-5": {}},
        "is_error": False,
        "result": json.dumps({"revision": "old", "status": "PASS", "evidence": "ok"}),
    }
    with pytest.raises(ValueError):
        verdict(r, "new")
    assert verdict(r, "old")["independent"]
    r["modelUsage"] = {"deepseek": {}}
    with pytest.raises(ValueError):
        verdict(r, "old")


def test_empty_vitest(tmp_path):
    with patch("kstack.project.subprocess.run") as run:
        run.return_value.returncode = 0
        run.return_value.stdout = '{"numPassedTests":0,"numFailedTests":0}'
        assert check("vitest", tmp_path, tmp_path, ["src/a.test.ts"])[0] is None


def test_ts_syntax_files(tmp_path):
    (tmp_path / "a.tsx").touch()
    (tmp_path / "b.py").touch()
    args = syntax(tmp_path, tmp_path)
    assert args[-1] == str(tmp_path / "a.tsx")
    assert str(tmp_path / "b.py") not in args
