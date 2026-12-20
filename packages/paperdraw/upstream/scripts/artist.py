#!/usr/bin/env python3
"""artist: one conversation per picture in a studio.

    artist.py say     STUDIO NUMBER --words WORDS.md [--back TURN]
    artist.py correct STUDIO NUMBER --faults FAULTS.md [FAULTS.md ...]
    artist.py propose STUDIO NUMBER

New artists are commissioned with round.py. Each letter and note carries its turn number. states/TURN holds picture and caption after begin, say or correct.
--back replaces the picture before the artist reads the new words.
"""
import argparse
import fcntl
import json
import pathlib
import re
import shutil
import string
import subprocess
import sys
import threading
import time

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import pymupdf  # noqa: E402

import ask  # noqa: E402
from figkit import MIN_TYPE
import models  # noqa: E402
import printpage  # noqa: E402

HARNESS = HERE.parent
PRINT, DRAW, KIT = HERE / "printpage.py", HERE / "illustrate.py", HERE / "figkit.py"
PAGE = "Draw by writing one web page, picture.html, in your folder (SVG, canvas or HTML). Set its size with @page {{ size: {w}pt {h}pt; margin: 0 }}. The width is fixed by the paper. {height}"
HEIGHT = {True: "The height is your decision.",
          False: "This height is a proposal. Aim for it or less, and take more where the composition gains from it."}
EMPHASES = ["colour: depth, contrast and harmony of the whole range",
            "structure and visual layers: what stands out, what recedes, how the parts are grouped",
            "density and fine detail: further levels of the same data, no empty areas, every mark finished"]
SCHEMES = ["warm earth tones with a deep red or wine accent", "cool greens and blues with one warm accent",
           "plum, violet and rose with a light neutral ground", "near-black ink and warm grey with one strong accent"]
PLOT = " A plot may instead be a Python script, picture.py, that writes picture.pdf at that width, with matplotlib and optionally the kit {kit} (notes: {notes})."
SEE = {True: "Print it with `{py} {pr} {source}` and inspect picture.png, which has three times the printed size.",
       False: "A printer outside your folder watches {source} and updates picture.pdf and picture.png about ten seconds after you save it; print.log appears if it cannot be printed. Inspect picture.png, which has three times the printed size."}
RUN = " Print a script with `{py} {pr} picture.py`."
ILLUSTRATE = {False: "If the figure needs an illustration, run `{py} {dr} NAME.png \"what is seen\"` (about 45 seconds, longer while others wait; give the command a timeout of 600000 ms; `--like EARLIER.png` keeps a character or style) and place the PNG with an <img>.",
              True: "If the figure needs an illustration, make it with your image generation tool, save the PNG in your folder and place it with an <img>."}


def part(name, heading=None, **fill):
    """A role, or the part of it under one heading, with its blanks filled."""
    t = (HARNESS / "roles" / f"{name}.md").read_text()
    first, *rest = ("\n" + t).split("\n# ")
    parts = {None: first, **{p.split("\n", 1)[0].strip(): p.split("\n", 1)[1] for p in rest}}
    return string.Template(parts[heading].strip()).substitute(fill)


def settings(studio):
    studio = pathlib.Path(studio).resolve(); conf = json.loads((studio / "studio.json").read_text())
    conf["table"] = conf["kind"] == "table"
    conf["whole"] = conf["kind"] != "first-figure"       # only Figure 1 is drawn without the appendix
    kinds = HARNESS / "kinds"; kind = "appendix" if conf.get("appendix") else conf["kind"]
    conf["guide"], conf["pool"] = kinds / kind / "guide.md", kinds / kind / "pool"
    for k in ("manuscript", "fonts", "look"):
        if conf.get(k):
            conf[k] = (studio / conf[k]).resolve()
    records = conf.get("records", [])
    conf["notes"] = {pathlib.Path("records") / pathlib.Path(p).name: note for p, note in records.items()} if isinstance(records, dict) else {}
    conf["records"] = [(studio / p).resolve() for p in records]
    conf["size"] = f"{conf['width']} pt ({conf['width'] / 28.35:.0f} cm) wide"
    home = next((p for p in studio.parents if p.name == "figures"), studio.parent)
    plan = home / "display-plan.md"
    conf["plan"] = plan if conf["whole"] and not conf.get("appendix") and plan.exists() else None
    return studio, conf


def supply(studio, conf, f, first):
    """Refresh what can change between turns; supply the records and references on the first."""
    root = conf["manuscript"]
    files, _ = ask.body(root, conf.get("main", "main.tex"), conf["whole"])
    shutil.rmtree(f / "paper", ignore_errors=True)
    for path, text in files.items():
        p = f / "paper" / path
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(ask.drop_design(text, conf.get("label")))
    if conf["plan"]:
        shutil.copy(conf["plan"], f / "display-plan.md")
    if (studio / "given").exists():                           # pictures that belong to the author's words
        shutil.copytree(studio / "given", f / "given", dirs_exist_ok=True)
    if conf.get("look"):
        shutil.copy(conf["look"], f / "look.png")
    if first:
        for name, items in (("records", conf["records"]), ("pool", sorted(conf["pool"].glob("*.png")))):
            if name == "pool" and not items:                  # experiment figures and the appendix have no references
                continue
            (f / name).mkdir(exist_ok=True)
            for p in items:
                shutil.copytree(p, f / name / p.name, dirs_exist_ok=True) if p.is_dir() else shutil.copy(p, f / name / p.name)


def inventory(folder, notes):
    lines = [f"{p}  {note}" for p, note in notes.items()]
    paths = (p.relative_to(folder) for name in ("display-plan.md", "given", "pool", "records", "paper") for p in ([folder / name] if (folder / name).is_file() else sorted((folder / name).rglob("*"))) if p.is_file())
    lines.extend(str(p) for p in paths if p not in notes)
    return "\n".join(lines)


def caption(folder, override=None):
    """Read the caption without its LaTeX wrapper and label."""
    text = pathlib.Path(override or folder / "caption.tex").read_text().strip()
    return re.sub(r"^\\caption\{(.*?)\}(?:\s*\\label\{[^}]*\})?$", r"\1", text, flags=re.S)


def picture_files(folder):
    for p in folder.iterdir():
        if p.name in ("session", "family", "reference", "print.log", "look.png", "display-plan.md", "given", "paper", "records", "pool", "states", "scratch", "__pycache__", "before.png"):
            continue
        if not re.fullmatch(r"(?:letter|note)-\d+\.md|run-\d+\.log", p.name):
            yield p


def copy_picture(source, to, replace=False):
    files = list(picture_files(pathlib.Path(source)))
    to.mkdir(parents=True, exist_ok=True)
    if replace:
        for p in picture_files(to):
            shutil.rmtree(p) if p.is_dir() else p.unlink()
    for p in files:
        shutil.copytree(p, to / p.name) if p.is_dir() else shutil.copy2(p, to / p.name)


def print_picture(f, force=False):
    page = f / ("picture.tex" if (f / "picture.tex").exists() else "picture.html")
    if not page.exists() or (f / "picture.py").exists():
        return
    png = f / "picture.png"
    sources = (q for p in picture_files(f) for q in (p.rglob("*") if p.is_dir() else [p])
               if q.is_file() and q not in (png, f / "picture.pdf", f / "caption.tex", f / "plan.md"))
    if force or not png.exists() or any(p.stat().st_mtime_ns > png.stat().st_mtime_ns for p in sources):
        r = subprocess.run([models.PYTHON, str(PRINT), str(page)], capture_output=True, text=True)
        if r.returncode:
            raise RuntimeError(f"{page.name} cannot be printed: {(r.stderr or r.stdout)[-1500:]}")


def watch(f, stop):
    """Print pages and tables outside the artist's sandbox while it works. A page saved half-way is printed again later."""
    while not stop.is_set():
        try:
            print_picture(f); (f / "print.log").unlink(missing_ok=True); stop.wait(3)
        except Exception as e:
            (f / "print.log").write_text(f"{e}\n"); stop.wait(8)


def incomplete(conf, f, force):
    """What is missing from a picture, as a sentence for its artist, or nothing."""
    try:
        print_picture(f, force)
    except RuntimeError as e:
        return str(e)
    missing = [n for n in ("picture.pdf", "picture.png", "caption.tex") if not (f / n).exists()]
    if missing:
        return "Missing: " + ", ".join(missing) + "."
    with pymupdf.open(f / "picture.pdf") as d:
        pages, width = len(d), d[0].rect.width
    if pages > 1:
        return f"picture.pdf has {pages} pages: the drawing runs over its sheet."
    if not conf["table"] and abs(width - conf["width"] * 72 / 72.27) > 5 and abs(width - conf["width"]) > 5:
        return f"picture.pdf is {width:.1f} pt wide instead of {conf['width']} pt."
    return ""


def typefaces(conf):
    if conf["table"]:
        return ""
    fonts = conf.get("fonts")
    plot = conf["kind"] != "first-figure"
    names = conf.get("typefaces")
    if names:
        text = "Typefaces of this paper: " + ", ".join(names) + ". Use no other."
    else:
        names = printpage.faces(printpage.FONTS)[1]
        text = "Available typefaces: " + ", ".join([*names, *(["Avenir (CSS family Avenir-Heavy for headings)", "Optima", "Times New Roman"] if sys.platform == "darwin" else [])]) + ". A web page names them in CSS."
    if plot:
        text += f" Font files for Python: {printpage.FONTS}" + (f", {fonts}" if fonts else "") + "."
    return text


def main_references(studio, conf, count):
    """A main reference for each new artist: those used least in this studio, in the order of the guide's table."""
    guide = conf["guide"].read_text()
    pool = sorted((p.name for p in conf["pool"].glob("*.png")), key=lambda n: (guide.find(n) if n in guide else len(guide), n))
    if not pool:
        sys.exit(f"Put at least one reference figure into {conf['pool']}.")
    used = [p.read_text().strip() for p in studio.glob("*/reference")]
    for _ in range(count):
        used.append(min(pool, key=used.count))
    return used[len(used) - count:]


def opening(studio, conf, f, family, source, keep, choice, colours=False):
    if conf["table"]:
        notes = (HARNESS / "references/tables.md").read_text()
        draw = "Write picture.tex as the table body in the paper, without float, caption or label. Read these notes.\n\n" + notes
        see = SEE[models.FAMILIES[family].PRINTS].format(py=models.PYTHON, pr=PRINT, source="picture.tex")
        illustrate = ""
    else:
        fill = dict(source="picture.html", w=conf["width"], h=conf.get("height", round(conf["width"] * 0.65)), py=models.PYTHON, pr=PRINT, dr=DRAW,
                    kit=KIT, notes=HARNESS / "references" / "plots.md", height=HEIGHT[conf["kind"] == "first-figure"])
        plot = conf["kind"] != "first-figure"
        draw, see = (PAGE + PLOT * plot).format(**fill), (SEE[models.FAMILIES[family].PRINTS] + RUN * plot).format(**fill)
        own = models.FAMILIES[family].IMAGES; none = not any(m.IMAGES for m in models.FAMILIES.values())
        illustrate = "" if conf.get("appendix") else "If the figure needs an illustration, draw it as SVG." if none else ILLUSTRATE[own].format(**fill)
    if source and pathlib.Path(source).resolve().is_relative_to(studio) and pathlib.Path(source).name.isdigit():
        number = pathlib.Path(source).name
        task = part("artist", "Colours", number=number, scheme=choice or SCHEMES[0]) if colours else part("artist", "Take over", number=number)
        if choice and not colours:
            task += "\n\n" + part("artist", "Emphasis", emphasis=choice)
    elif source:
        (f / "plan.md").unlink(missing_ok=True)
        task = part("artist", "Carry on", keep=keep or "its colours, its lettering and the way its parts are drawn")
    elif conf["kind"] == "first-figure":
        choice = choice or main_references(studio, conf, 1)[0]
        (f / "reference").write_text(choice + "\n")
        task = part("artist", "First figure", reference=choice)
    elif conf.get("appendix"):
        task = part("artist", "Appendix")
    else:
        task = part("artist", "Table" if conf["table"] else "Experiment", form=choice or "first")
    role = part("artist", folder=f, task=task, draw=draw, see=see, illustrate=illustrate, typefaces=typefaces(conf), minimum=f"{MIN_TYPE:g}")
    text = [f"You draw {conf['what']}, {conf['size']}.", inventory(f, conf["notes"])]
    if conf.get("look"):
        text.append("look.png is the Figure 1 chosen for this paper. Match its typography and level of finish. Every colour keeps the meaning it has there.")
    text.append(conf["guide"].read_text().strip())
    if (studio / "author.md").exists():
        text.append("# The author's words on this display\n\nThey take precedence over everything above.\n\n" + (studio / "author.md").read_text().strip())
    return role, "\n\n".join(text)


def work(studio, name, do, family=None, files=(), source=None, back=None, effort="high", choice=None, colours=False):
    """Run one turn of the artist's conversation. If its family fails, the other one takes the work over."""
    studio, conf = settings(studio); f = studio / name
    if do == "begin":
        f.mkdir()
    else:
        family, session = ((f / n).read_text().strip() for n in ("family", "session"))
    supply(studio, conf, f, do == "begin")
    source, _, keep = str(source or "").partition(":")
    if back:
        copy_picture(f / "states" / str(back), f, replace=True)
    if do == "say":
        shutil.copy(f / "picture.png", f / "before.png")
    given = "\n\n".join(pathlib.Path(p).read_text().strip() for p in files)
    task = "" if do == "begin" else ("Your folder again holds the earlier state of the picture, which the author prefers.\n\n" if back else "") + part("artist", do.capitalize()) + ("\n\n" + given if given else "")

    def turn(family, role, text, session):
        n = len(list(f.glob("note-*.md"))) + 1
        (f / f"letter-{n}.md").write_text((role + "\n\n---\n\n" if role else "") + text + "\n")
        read = [KIT, HERE, HARNESS / "fonts", HARNESS / "references"] + ([conf["fonts"]] if conf.get("fonts") else [])
        options = dict(system=role, session=session, read=read, write=[f], commands=[f"{models.PYTHON} {PRINT}", f"{models.PYTHON} {DRAW}"], effort=effort, log=f / f"run-{n}.log")
        if models.FAMILIES[family].PRINTS:
            r = models.turn(family, text, f, **options)
        else:
            stop = threading.Event(); w = threading.Thread(target=watch, args=(f, stop)); w.start()
            try:
                r = models.turn(family, text, f, **options)
            finally:
                stop.set(); w.join()
        (f / "family").write_text(family + "\n"); (f / "session").write_text(r["session"] + "\n"); (f / f"note-{n}.md").write_text(r["text"] + "\n")
        log(studio, name, do, family, r)
        return r

    def finish(family, role, text, session=None):
        r = turn(family, role, text, session)
        if do == "propose":
            return r
        for left in (2, 1, 0):
            lack = incomplete(conf, f, force=not models.FAMILIES[family].PRINTS)
            if not lack:
                break
            if not left:
                raise RuntimeError(lack)
            r = turn(family, None, f"The picture is not finished. {lack} Correct this and finish the picture.", r["session"])
        r["state"] = len(list(f.glob("note-*.md")))
        copy_picture(f, f / "states" / str(r["state"]))
        return r

    def start(family):
        for p in list(picture_files(f)):
            shutil.rmtree(p) if p.is_dir() else p.unlink()
        if source:
            copy_picture(source, f)
        return finish(family, *opening(studio, conf, f, family, source, keep, choice, colours))

    try:
        return start(family) if do == "begin" else finish(family, None, task, session)
    except (RuntimeError, OSError, subprocess.SubprocessError) as first:
        other = models.other(family)
        print(f"{name}: a new conversation ({other}) takes over from {family} ({str(first)[:160]})", flush=True)
        try:
            if do == "begin":
                return start(other)
            role, text = opening(studio, conf, f, other, str(f), "", None)
            return finish(other, role, text + "\n\n" + task)
        except (RuntimeError, OSError, subprocess.SubprocessError) as second:
            raise RuntimeError(f"not finished. {family}: {str(first)[:300]} | {other}: {str(second)[:300]}") from None


def log(studio, who, what, family, r):
    path = pathlib.Path(studio) / "runs.tsv"
    with open(path, "a") as g:
        fcntl.flock(g, fcntl.LOCK_EX)
        if not path.stat().st_size:
            g.write("when\twho\twhat\tfamily\tseconds\tturns\ttokens_in\ttokens_out\n")
        g.write("\t".join(map(str, (time.strftime("%m-%d %H:%M"), who, what, family, r["seconds"], r["turns"], r["in"], r["out"]))) + "\n")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("do", choices=["say", "correct", "propose"]); ap.add_argument("studio"); ap.add_argument("name")
    ap.add_argument("--back", type=int)
    ap.add_argument("--words", nargs=1, default=[]); ap.add_argument("--faults", nargs="+", default=[]); ap.add_argument("--effort", default="high")
    a = ap.parse_args()
    r = work(a.studio, a.name, a.do, files=a.words or a.faults, back=a.back, effort=a.effort)
    print(f"{a.name}: {r['seconds']} s, {r['out']} tokens" + (f", state {r['state']}" if "state" in r else "") + f"\n\n{r['text']}")
