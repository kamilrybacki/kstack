# Installation

Instructions for the agent that installs this harness on a machine. The procedure, the instructions for the artists and the scripts are finished and stay as they are. What differs from machine to
machine is one thing: how a model is called. You connect that here, once, and test it. Afterwards nobody decides anything about models again; the commands in [ORGANIZER.md](ORGANIZER.md) simply work.

It runs on macOS and Linux, and on Windows inside WSL.

## 1. Programs

```bash
cd /path/to/PaperDraw
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
```

- Chrome or Chromium prints the figures. If it is not found by itself, set `CHROME` to its path.
- `tectonic` or `latexmk` prints tables and shows figures on their page.

## 2. The interface to the models

Look at what this machine has, and ask the user which of it to use. Both ways of paying work: a program signed in with a subscription, or the same program with an API key.

| on this machine | what you write |
|---|---|
| Claude Code and Codex | both families: copy `interface/installed.example.py` to `interface/installed.py` |
| one of the two | the same file with one family |
| another agent program, or only an API key | a module of your own in `interface/`, see below, and its entry in `installed.py` |

Set in `installed.py`:

- `MODEL`: the strongest model the account offers. The quality of the figures depends on it more than on anything else here.
- `PROGRAM`: the path, if the program is not on the PATH or a wrapper selects the account. `codex.HOME`: the folder of its sign-in, if it is not `~/.codex`.
- `PLACES`: how many conversations the account carries at once.

Two families are better than one, because their pictures differ more. One is sufficient: it draws all versions.

The programs' options change. If a call fails because of an option, read the program's `--help` and correct the module. Never read, print or store a credential; a key stays in the variable where the
program looks for it.

### A module of your own

It offers the same names as `interface/claude_code.py`, which is the shortest example: `PROGRAM`, `MODEL`, `PLACES`, `PRINTS` (an artist can run the print command itself, which starts Chrome), `IMAGES` (it has a tool that
generates images), and

```python
turn(text, folder, system=None, session=None, images=(), read=(), write=(), commands=(), helper=False, effort="high", timeout=2700, log=None)
```

| argument | meaning |
|---|---|
| `text`, `system` | the letter, and the role of a new conversation |
| `folder` | the working directory |
| `session` | continue this conversation; without it a new one begins |
| `images` | pictures the model must see |
| `read`, `write` | folders and files it may read and folders it may write; without `write` it only reads |
| `commands` | beginnings of the commands it may run |
| `helper` | a helper reads the whole disk and runs any command; it writes only to `write` |
| `log` | a file for the raw output |

It returns a dict with `text`, `session`, `seconds`, `turns`, `in` and `out` (tokens, or None), and raises `RuntimeError` with the message of the service if there is no answer. Repetition, waiting places and the change to the other
family are handled in `scripts/models.py`.

**A bare API** answers with text. An artist needs more: it writes files, runs the print command, opens its picture and corrects it, over many rounds. Use the agent kit of the provider, or a loop with these four tools that keeps the messages of
a session in a file.

## 3. Test

```bash
.venv/bin/python scripts/models.py check
```

Every installed family must show `yes` throughout: it writes a file, sees a picture, continues a conversation and, if `PRINTS` is set, prints a page. If `prints` fails because its sandbox starts no browser, set `PRINTS = False`; a printer outside
then watches its folder. Do not go on while anything else says `NO`.

## 4. Reference figures

`kinds/first-figure/pool/` holds one reference figure for Figure 1. Ask the user whether they want to add figures they admire or replace it; `README.md` in that folder says how. The harness also works with the one supplied.

## 5. Make it known

Link the folder into the skills folder of the user's agent, for example `~/.claude/skills/paperdraw` or `~/.codex/skills/paperdraw`. Tell the user in a few sentences which models are connected, whether they are billed by use, and that a Figure 1 takes
four long conversations.
