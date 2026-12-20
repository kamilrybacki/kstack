#!/usr/bin/env python3
"""round: draw pictures together or proofread the author's pick.

    round.py draw  STUDIO COUNT [--carry FOLDER]         new artists; with --carry half of them carry on the earlier picture in FOLDER
    round.py draw  STUDIO COUNT --from NUMBER|FOLDER     artists who take over a picture, each with an emphasis of its own
    round.py draw  STUDIO COUNT --from ... --colours     the same picture, each artist with another colour scheme
    round.py proof STUDIO NUMBER
"""
import argparse
import pathlib
import re
import sys
from datetime import datetime

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import artist  # noqa: E402
import ask  # noqa: E402
import figcheck  # noqa: E402
import models  # noqa: E402
import sheet  # noqa: E402

NUMBER = r"(?<![\w.])\d[\d,]*(?:\.\d+)?|(?<![\w\d])\.\d+"


def strays(page, sources):
    """Printed numbers absent from the sources, allowing for rounding and percentages."""
    held = {float(n.replace(",", "")) for t in sources for n in re.findall(NUMBER + r"|\d+\.\d+(?:[eE]-?\d+)?", t) if n.strip(",.")}
    odd = []
    for n in sorted(set(re.findall(NUMBER, " ".join(page.get_text().split())))):
        v, d = float(n.replace(",", "")), len(n.partition(".")[2])
        if (d or v >= 20) and not any(abs(x - v) <= 0.5001 * 10 ** -d or abs(100 * x - v) <= 0.5001 * 10 ** -d for x in held):
            odd.append(n)
    return odd


def draw(studio, conf, specs, colours=False):
    start = 1 + max((int(p.name) for p in studio.iterdir() if p.name.isdigit() and p.is_dir()), default=0)
    fresh = [n for n, spec in enumerate(specs, start) if ":" not in spec]
    if conf["kind"] == "first-figure":                        # a main reference for each new artist
        choices = dict(zip(fresh, artist.main_references(studio, conf, len(fresh)))) if fresh else {}
    else:                                                     # the two forms of the plan in turn
        choices = dict(zip(fresh, ["first", "second"] * len(fresh)))
        if fresh and not conf["plan"] and not conf.get("appendix"):
            sys.exit("No display plan. Have figures/display-plan.md written first: ORGANIZER.md, \"Plan the displays\".")
    over = [n for n, spec in enumerate(specs, start) if ":" in spec]        # each refines with an emphasis or a scheme of its own
    if colours and fresh:
        sys.exit("--colours gives an existing picture another scheme: add --from.")
    kinds = artist.SCHEMES if colours else artist.EMPHASES
    if colours or len(over) > 1:                              # one artist alone takes a picture over as it is
        choices.update({n: kinds[i % len(kinds)] for i, n in enumerate(over)})
    out = studio / "shown" / f"{start}-{start + len(specs) - 1}"
    out.mkdir(parents=True)

    def picture(item):
        n, spec = item
        name = str(n)
        family, _, source = spec.partition(":")
        try:
            artist.work(studio, name, "begin", family, source=source, choice=choices.get(n), colours=colours)
            artist.copy_picture(studio / name, out / name)
        except Exception as e:
            print(f"{name} failed: {e}", flush=True)
            return
        png = out / name / "picture.png"
        print(f"{name} ({(studio / name / 'family').read_text().strip()}) {png}", flush=True)
        return name, png

    pictures = [p for p in ask.together(picture, enumerate(specs, start)) if p]
    if pictures:
        sheet.grid(pictures, out / "sheet.png")


def faults(conf, folder):
    width = conf["width"] * 72 / 72.27 if conf["table"] else conf["width"]
    page, _, found = figcheck.check(folder / "picture.pdf", width)
    _, body = ask.body(conf["manuscript"], conf.get("main", "main.tex"), conf["whole"])
    sources = [ask.drop_design(body, conf.get("label"))]
    sources.extend(p.read_text(errors="replace") for p in (folder / "records").rglob("*") if p.suffix in (".tex", ".json", ".jsonl", ".csv", ".md", ".txt"))
    odd = strays(page, sources)
    errors = sorted({f"{g}: {m}" for level, g, m in found if level == "ERROR"})
    if odd:
        errors.append("numbers found in neither the paper nor the records: " + ", ".join(odd))
    return "".join(f"- {e}\n" for e in errors) or "None.\n"


def proof(studio, conf, name):
    folder = studio / name
    out = studio / "shown" / "proof" / datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    artist.copy_picture(folder, out / "before")
    records = folder / "records"
    files = ", ".join(str(p) for p in sorted(records.rglob("*")) if p.is_file()) if records.exists() else ""
    text = artist.part("proofreader", size=conf["size"], records=f"its data files ({files})" if files else "the tables of the paper")
    text += "\n\n" + ask.paper(conf["manuscript"], conf.get("label"), conf.get("main", "main.tex"), conf["whole"])
    text += "\n# The caption\n\n" + artist.caption(folder)

    def report(item):
        n, family = item
        path = out / f"faults-{n}-{family}.md"
        if family == "script":
            path.write_text(faults(conf, folder))
        else:
            try:
                r = ask.ask(family, text, [("figure", folder / "picture.png")], [records])
            except RuntimeError:                              # the other family and the script still report
                path.write_text("None.\n")
                return path
            path.write_text(r["text"] + "\n")
            artist.log(studio, name, "proof", family, r)
        return path

    files = ask.together(report, [(1, models.NAMES[0]), (2, models.NAMES[-1]), (3, "script")])
    r = artist.work(studio, name, "correct", files=files)
    (out / "corrections.md").write_text(r["text"] + "\n")
    artist.copy_picture(folder, out / "after")
    pictures = [(when, out / when / "picture.png") for when in ("before", "after")]
    sheet.grid(pictures, out / "before-after.png")
    before, after = (p.read_bytes() for _, p in pictures)
    print("PNG changed" if before != after else "PNG unchanged", out)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="step", required=True)
    d = sub.add_parser("draw"); d.add_argument("studio"); d.add_argument("count", type=int); d.add_argument("--colours", "--colors", action="store_true"); d.add_argument("--from", dest="source"); d.add_argument("--carry")
    p = sub.add_parser("proof"); p.add_argument("studio"); p.add_argument("number")
    a = ap.parse_args()
    studio, conf = artist.settings(a.studio)
    if a.step == "draw":
        source = str(studio / a.source) if a.source and (studio / a.source).is_dir() else a.source and str(pathlib.Path(a.source).resolve())
        carried = [f":{pathlib.Path(a.carry).resolve()}" if a.carry and i % 2 == 0 else f":{source}" if source else "" for i in range(a.count)]
        draw(studio, conf, [family + c for family, c in zip(models.share(a.count), carried)], a.colours)
    else:
        proof(studio, conf, a.number)
