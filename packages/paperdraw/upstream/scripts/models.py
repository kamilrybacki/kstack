#!/usr/bin/env python3
"""models: the calls of the harness, on top of the interface installed on this machine.

    models.py            list what is installed
    models.py check      try every installed model: answer, continue, see a picture, write a file

interface/installed.py names one or two model families; INSTALL.md describes how it is written. Everything else in this repository calls turn().
"""
import contextlib
import fcntl
import pathlib
import re
import subprocess
import sys
import tempfile
import time

HOME = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HOME / "interface"))
try:
    from installed import FAMILIES
except ModuleNotFoundError as e:
    sys.exit(f"The interface to the models is not installed ({e}). Follow INSTALL.md.")
NAMES = list(FAMILIES)
PYTHON = sys.executable
SLOTS = pathlib.Path(tempfile.gettempdir()) / "paperdraw"
BLOCKED = re.compile(r"usage limit|hit your [\w -]*limit|[\w-]+ limit reached|out of (?:credits|usage)|/login|log in|logged (?:in|out)|sign in|unauthori[sz]ed|"
                     r"authenticat|token (?:has )?expired|invalid api key|insufficient_quota|credit balance", re.I)


class Unavailable(RuntimeError):
    """The family answers nobody until its limit is reset or the author signs in again."""


def other(family):
    """The family that takes over; with one family installed, a new conversation of the same one."""
    return NAMES[(NAMES.index(family) + 1) % len(NAMES)]


def share(count):
    """Divide artists between the families: four become two and two."""
    return [NAMES[i * len(NAMES) // count] for i in range(count)]


@contextlib.contextmanager
def slot(family, short):
    """Hold one of the family's places, shared by every script on this machine. A short call has two places of its own."""
    SLOTS.mkdir(exist_ok=True)
    n = FAMILIES[family].PLACES
    while True:
        for i in ([n, n + 1] if short else []) + list(range(n)):
            f = open(SLOTS / f"{family}-{i}", "w")
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                f.close()
                continue
            try:
                yield
                return
            finally:
                f.close()
        time.sleep(2)


def turn(family, text, folder, short=False, **options):
    """One turn. A failed call is repeated after 10 and 60 seconds, one that ran out of time once."""
    waits = [10, 60]
    options.update({k: [pathlib.Path(p).resolve() for p in options.get(k, ())] for k in ("images", "read", "write")})
    while True:
        try:
            with slot(family, short):
                return FAMILIES[family].turn(text, pathlib.Path(folder).resolve(), **options)
        except (RuntimeError, OSError, subprocess.TimeoutExpired) as e:
            if BLOCKED.search(str(e)) and not isinstance(e, subprocess.TimeoutExpired):
                raise Unavailable(f"{family}: {str(e)[:300]}") from None
            if not waits:
                raise RuntimeError(f"{family}: {str(e)[:300]}") from None
            wait = waits.pop(0)
            if isinstance(e, subprocess.TimeoutExpired):
                waits.clear()
        time.sleep(wait)


def check(family):
    """Two short turns that use everything an artist needs."""
    from PIL import Image, ImageDraw
    command = f"{sys.executable} {HOME / 'scripts' / 'printpage.py'}"
    with tempfile.TemporaryDirectory(prefix="interface-") as tmp:
        hold = pathlib.Path(tmp).resolve()
        im = Image.new("RGB", (400, 200), "white"); ImageDraw.Draw(im).ellipse((100, 20, 260, 180), fill=(200, 30, 30)); im.save(hold / "shape.png")
        (hold / "page.html").write_text("<style>@page{size:200pt 60pt;margin:0}</style><p>Hello")
        task = "Remember the word juniper. Open shape.png with your tool for viewing images and write its shape and its colour in two words into seen.txt."
        if FAMILIES[family].PRINTS:
            task += f" Then run `{command} page.html`."
        first = turn(family, task + " Answer with the word done.", hold, write=[hold], read=[HOME], commands=[command], effort="low")
        again = turn(family, "Which word were you to remember? Answer with the word alone.", hold, session=first["session"], write=[hold], read=[HOME], effort="low")
        seen = (hold / "seen.txt").read_text().lower() if (hold / "seen.txt").exists() else ""
        found = {"writes": bool(seen), "sees": "red" in seen and any(s in seen for s in ("circle", "ellipse", "oval", "disc")), "continues": "juniper" in again["text"].lower()}
        if FAMILIES[family].PRINTS:
            found["prints"] = (hold / "page.pdf").exists()
    print(f"{family}: " + ", ".join(f"{k} {'yes' if v else 'NO'}" for k, v in found.items()))
    return all(found.values())


if __name__ == "__main__":
    if sys.argv[1:] == ["check"]:
        sys.exit(not all([check(f) for f in NAMES]))
    for name, module in FAMILIES.items():
        print(f"{name}: {module.MODEL} through {module.PROGRAM}, {module.PLACES} at once, prints {module.PRINTS}, images {module.IMAGES}")
