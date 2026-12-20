#!/usr/bin/env python3
r"""onpage: see a picture on its page of the paper, without touching the manuscript.

    onpage.py STUDIO PICTURE.pdf OUT.png [--caption CAPTION.tex] [--end "last words of the body"]

A copy of the paper takes a replacement PDF or the table body beside it in picture.tex.
For a new float set "before" to [file, exact text] in studio.json. The caption defaults to caption.tex beside the PDF.
"""
import argparse
import pathlib
import re
import shutil
import sys
import tempfile
import unicodedata

import pymupdf

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import printpage  # noqa: E402
import artist  # noqa: E402


def letters(t):
    return re.sub(r"[\s-]", "", unicodedata.normalize("NFKC", t))


ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
ap.add_argument("studio"); ap.add_argument("picture"); ap.add_argument("out"); ap.add_argument("--caption"); ap.add_argument("--end")
a = ap.parse_args()
_, conf = artist.settings(a.studio); main = pathlib.Path(conf.get("main", "main.tex")); label = "\\label{" + conf["label"] + "}"
with tempfile.TemporaryDirectory(prefix="onpage-", ignore_cleanup_errors=True) as hold:
    m = pathlib.Path(hold) / "paper"
    shutil.copytree(conf["manuscript"], m, ignore=shutil.ignore_patterns(".git", "*.aux", "*.log", "drafts", "review"))
    kind = "table" if conf["table"] else "figure"
    caption = artist.caption(pathlib.Path(a.picture).parent, a.caption)
    title = "\\caption{" + caption + "}\n" + label
    width = str(conf["width"]) + "pt"
    if conf["table"]:
        body = pathlib.Path(a.picture).with_suffix(".tex").read_text()
        body = rf"\begin{{minipage}}{{{width}}}\centering" + "\n" + body + "\n" + r"\end{minipage}"
    else:
        slot = conf.get("slot", "picture.pdf")
        (m / slot).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(a.picture, m / slot)
        body = rf"\includegraphics[width={width}]{{{slot}}}"

    if "before" in conf:
        parts = [title, body] if conf["table"] else [body, title]
        wide = conf["width"] > 300                         # across both columns; in a one-column paper the star changes nothing
        env = kind + "*" * wide
        block = "\n".join(["\\begin{" + env + "}" + ("[t]" if wide else "[htbp]"), r"\centering", *parts, "\\end{" + env + "}"])
        file, anchor = conf["before"]
        p = m / file
        t = p.read_text()
        i = t.index(anchor)
        p.write_text(t[:i] + block + "\n\n" + t[i:])
    else:
        columns = any(re.search(r"\\begin\{(?:figure|table)\*\}", p.read_text()) for p in m.rglob("*.tex"))    # a paper in two columns
        for p in m.rglob("*.tex"):
            t = p.read_text()
            if label in t:
                i = t.index(label)
                start = t.rindex("\\caption{", 0, i)
                tail = t[i + len(label):]
                opened = re.search(r".*\\begin\{" + kind + r"\*?\}(?:\[[^]]*\])?", t[:i], re.S).end()
                end = re.search(r"(?:\\vspace\*?\{[^}]*\}\s*)?\\end\{" + kind + r"\*?\}", tail)
                at = t.rindex("\\begin{" + kind, 0, i); starred = t.startswith("\\begin{" + kind + "*}", at)
                if columns and starred != (conf["width"] > 300):           # the display has changed its span
                    env = kind + "*" * (conf["width"] > 300); parts = [title, body] if conf["table"] else [body, title]
                    stop = re.search(r"\\end\{" + kind + r"\*?\}", tail).end()
                    p.write_text(t[:at] + "\n".join(["\\begin{" + env + "}[t]", r"\centering", *parts, "\\end{" + env + "}"]) + tail[stop:])
                elif conf["table"]:
                    p.write_text(t[:start] + title + "\n\\centering\n" + body + "\n" + tail[end.start():])
                elif pathlib.Path(slot).stem in t[opened:i]:
                    p.write_text(t[:start] + title + tail)
                else:                                          # the float holds a placeholder: the figure takes its place
                    p.write_text(t[:opened] + "\n\\centering\n" + body + "\n" + title + "\n" + tail[end.start():])
    r = printpage.latex(str(main), m)
    pdf, log, aux = (m / main.with_suffix(s) for s in (".pdf", ".log", ".aux"))
    if not pdf.exists():
        sys.exit(f"no PDF (exit {r.returncode}) {(r.stderr or r.stdout)[-600:]}")
    d = pymupdf.open(pdf); undefined = len(re.findall(r"(?:Reference|Citation) `[^']*' .*undefined", log.read_text(errors="replace")))
    number, page = re.search(r"\\newlabel\{" + re.escape(conf["label"]) + r"\}\{\{([^}]*)\}\{(\d+)\}", aux.read_text(errors="replace")).groups()
    print(f"exit {r.returncode}, {len(d)} pages, {undefined} undefined, {kind} {number} on page {page}")
    end = a.end or conf.get("end")
    if end:
        print("the body ends on page", next((i for i, p in enumerate(d, 1) if letters(end) in letters(p.get_text())), "?"))
    d[int(page) - 1].get_pixmap(matrix=pymupdf.Matrix(2, 2)).save(a.out); print(a.out)
