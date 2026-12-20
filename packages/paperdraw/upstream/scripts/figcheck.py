#!/usr/bin/env python3
r"""figcheck: the faults of print in a figure's PDF, and what it is set in.

    figcheck.py FIGURE.pdf [--width W] [--floor PT]

It reads the PDF itself, so it works for a matplotlib figure and for a page printed by Chrome alike. It judges no looks.

  page        as wide as the slot the figure is included at (--width: \the\textwidth or the column width, in points)
  fonts       every face embedded; Type 3 glyph programs reported (some venues refuse them)
  type        the sizes in use; nothing under --floor
  collisions  text on text, text cut by the page edge; as warnings text on a small mark and a line through text, which a badge or a gap in
              a line also give (labels set at a slant give false ones)
  strokes     the widths in use; nothing under 0.4 pt
"""
import argparse
import collections
import pathlib
import sys

import pymupdf
from figkit import MIN_TYPE


def ink_box(span):
    """A span's box without the ascender and descender slack of its line box, by reading direction."""
    x0, y0, x1, y1 = span["bbox"]
    dx, dy = span["dir"]
    if abs(dx) >= abs(dy):                        # horizontal text
        h = y1 - y0
        return pymupdf.Rect(x0 + 0.3, y0 + 0.22 * h, x1 - 0.3, y1 - 0.20 * h)
    w = x1 - x0                                   # text turned a quarter turn
    return pymupdf.Rect(x0 + 0.21 * w, y0 + 0.3, x1 - 0.21 * w, y1 - 0.3)


def seg_hits(p, q, r):
    """Does the segment p-q pass through the rectangle r? (Liang-Barsky)"""
    t0, t1 = 0.0, 1.0
    for d, lo, hi, s in ((q.x - p.x, r.x0, r.x1, p.x), (q.y - p.y, r.y0, r.y1, p.y)):
        if abs(d) < 1e-9:
            if s < lo or s > hi:
                return False
            continue
        a, b = sorted(((lo - s) / d, (hi - s) / d))
        t0, t1 = max(t0, a), min(t1, b)
        if t0 > t1:
            return False
    return True


def check(pdf, width, floor=MIN_TYPE):
    """Returns the page, the facts (lines) and the findings (level, group, message)."""
    doc = pymupdf.open(pdf); page = doc[0]; W, H = page.rect.width, page.rect.height
    facts = [f"page       {W:.1f} x {H:.1f} pt, {len(doc)} page(s)"]; found = set()
    if abs(W - width) > 0.75:
        found.add(("ERROR", "page", f"width {W:.1f} pt, the slot is {width:g} pt"))
    if len(doc) > 1:
        found.add(("ERROR", "page", "the content runs over onto a second page"))
    type3 = 0
    for _, ext, kind, base, *_ in page.get_fonts(full=True):
        if kind == "Type3":
            type3 += 1
            continue
        facts.append(f"font       {base}  {kind}  {'embedded ' + ext if ext != 'n/a' else 'NOT EMBEDDED'}")
        if ext == "n/a":
            found.add(("ERROR", "fonts", f"{base} is not embedded"))
    if type3:
        found.add(("WARN", "fonts", f"{type3} Type 3 glyph program(s)"))

    spans = [dict(sp, dir=line.get("dir", (1.0, 0.0)), line=(block["number"], i))
             for block in page.get_text("dict")["blocks"] for i, line in enumerate(block.get("lines", [])) for sp in line["spans"] if sp["text"].strip()]
    sizes = collections.Counter(round(sp["size"] * 2) / 2 for sp in spans)
    facts.append("type       " + ", ".join(f"{s:g} pt x{n}" for s, n in sorted(sizes.items())) + f"  ({sum(len(sp['text'].split()) for sp in spans)} words)")
    for sp in spans:
        if sp["size"] < floor - 0.05:
            found.add(("ERROR", "type", f"{sp['size']:.1f} pt, under {floor:g}: '{sp['text'].strip()[:40]}'"))

    boxes = [(ink_box(sp), sp) for sp in spans]
    for i, (a, sa) in enumerate(boxes):
        if a.x0 < -0.2 or a.y0 < -0.2 or a.x1 > W + 0.2 or a.y1 > H + 0.2:
            found.add(("ERROR", "collisions", f"text cut by the page edge: '{sa['text'].strip()[:40]}'"))
        for b, sb in boxes[i + 1:]:
            over = a & b
            s, r = sa["text"].strip(), sb["text"].strip()
            if sa["line"] != sb["line"] and s not in r and r not in s and not over.is_empty and over.get_area() > 0.5:   # a halo is the same text twice
                found.add(("ERROR", "collisions", f"text on text: '{sa['text'].strip()[:28]}' / '{sb['text'].strip()[:28]}'"))
    widths = collections.Counter(); marks, segs = [], []
    for d in page.get_drawings():
        r = d["rect"]
        if d.get("fill") is not None and 1.5 <= r.width <= 12 and 1.5 <= r.height <= 12:
            marks.append(r)
        if d.get("color") is not None and d.get("width"):
            widths[round(d["width"], 2)] += 1
            segs += [(it[1], it[2]) for it in d["items"] if it[0] == "l"]
    for a, sa in boxes:
        t = sa["text"].strip()[:32]
        if any(not (a & m).is_empty and (a & m).get_area() > 0.3 for m in marks):
            found.add(("WARN", "collisions", f"text on a mark: '{t}' at ({a.x0:.0f}, {a.y0:.0f}) pt"))
        core = pymupdf.Rect(a.x0 + 0.6, a.y0 + 0.6, a.x1 - 0.6, a.y1 - 0.6)
        if not core.is_empty and any(seg_hits(p, q, core) for p, q in segs):
            found.add(("WARN", "collisions", f"a line passes through text: '{t}'"))
    if widths:
        facts.append("strokes    " + ", ".join(f"{w:g} pt x{n}" for w, n in sorted(widths.items())))
        if min(widths) < 0.4:
            found.add(("WARN", "strokes", f"thinnest stroke {min(widths):g} pt; under 0.4 pt fades in print"))
    return page, facts, sorted(found)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("pdf", type=pathlib.Path); ap.add_argument("--width", type=float, default=468.0); ap.add_argument("--floor", type=float, default=MIN_TYPE)
    a = ap.parse_args()
    page, facts, found = check(a.pdf, a.width, a.floor)
    print(f"figcheck {a.pdf}", *("  " + f for f in facts), *(f"  {level:5s} {group}: {msg}" for level, group, msg in found), sep="\n")
    errors = sum(level == "ERROR" for level, *_ in found); print(f"  {errors} error(s), {len(found) - errors} warning(s)")
    sys.exit(1 if errors else 0)
