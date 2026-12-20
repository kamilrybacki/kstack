#!/usr/bin/env python3
"""illustrate: one small illustration for a figure (a character, an object, a scene), made by an installed model that has an image tool.

    illustrate.py OUT.png "what is seen" [--like PNG ...]

It stands on plain white and holds no text. --like gives earlier illustrations of the same figure, so that a character or a
manner comes back. About 45 seconds, after a possible wait for a free place. Artists without an image tool of their own call this.
"""
import argparse
import pathlib
import shutil
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import models  # noqa: E402

ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
ap.add_argument("out"); ap.add_argument("what"); ap.add_argument("--like", nargs="*", default=[])
a = ap.parse_args()
family = next((name for name, m in models.FAMILIES.items() if m.IMAGES), None)
if not family:
    sys.exit("No installed model generates images. Draw the illustration as SVG.")
with tempfile.TemporaryDirectory(prefix="illustration-") as tmp:
    hold = pathlib.Path(tmp).resolve()
    try:
        r = models.turn(family, f"Make one illustration with your image generation tool and save it in the current folder as picture.png.\n\nWhat is seen: {a.what}\n\n"
                         "It is printed small inside a figure of a research paper: few shapes, clear silhouette, plain white background, no text or numbers in it."
                         + (" The attached pictures belong to the same figure: keep their characters, manner, line and colours." if a.like else "")
                         + " If no image tool is available, say so in one line and write nothing.\n",
                         hold, write=[hold], images=a.like, effort="low", timeout=600, short=True)
    except RuntimeError as e:
        sys.exit(f"No illustration can be made now ({str(e)[:120]}). Finish the figure without it.")
    if not (hold / "picture.png").exists():
        sys.exit("no illustration: " + r["text"][:300])
    shutil.copy(hold / "picture.png", a.out); print(a.out)
