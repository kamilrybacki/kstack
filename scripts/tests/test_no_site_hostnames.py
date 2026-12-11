"""No real site hostname may appear in repo files: fixtures use ``main-host`` and ``*.example.invalid``."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
# Built from parts so this guard does not contain the string it forbids.
FORBIDDEN = ('lw' + '-main', 'dpdns' + '.org', 'kamilandrzej' + 'rybacki.')
SUFFIXES = {'.py', '.md', '.json', '.sh', '.ps1', '.yaml', '.yml', '.toml', '.txt'}
SKIP_DIRS = {'.git', 'node_modules', '__pycache__', 'graft'}


def _tracked_text_files() -> list[Path]:
    files = []
    for path in ROOT.rglob('*'):
        if not path.is_file() or path.suffix not in SUFFIXES or path.name == 'package-lock.json':
            continue
        if SKIP_DIRS & set(path.relative_to(ROOT).parts):
            continue
        files.append(path)
    return files


def test_no_real_hostname_in_repo_files() -> None:
    offenders = []
    for path in _tracked_text_files():
        text = path.read_text(encoding='utf-8', errors='ignore')
        for needle in FORBIDDEN:
            if needle in text:
                offenders.append(f'{path.relative_to(ROOT)}: {needle}')
    assert not offenders, offenders
