#!/usr/bin/env python3
"""ask: give a helper a written job, or put one question to a model.

    ask.py work NAME BRIEF.md [--write DIR ...] [--on]
    ask.py FAMILY OUT.md ASK.md [--image [LABEL=]PNG ...] [--read PATH ...]

work writes NAME-1.md and NAME.session; repeat it with --on to continue the conversation. The first writable folder is the working directory. While it
runs, a printer outside the helper's sandbox prints the pages it asks for. FAMILY is one of those installed; a question starts a fresh conversation.
"""
import argparse
import json
import pathlib
import re
import shutil
import sys
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import models  # noqa: E402
import printpage  # noqa: E402


def ask(family, text, images=(), read=(), effort="high"):
    """Ask one family with labelled images and readable paths."""
    with tempfile.TemporaryDirectory(prefix="ask-") as tmp:
        hold = pathlib.Path(tmp).resolve()
        copies = [shutil.copy(p, hold / f"{label}{pathlib.Path(p).suffix}") for label, p in images]
        return models.turn(family, text, hold, images=copies, read=read, effort=effort)


def together(function, items):
    with ThreadPoolExecutor() as pool:
        return list(pool.map(function, items))


def report(out, r):
    out.write_text(r["text"] + "\n")
    print(f"{out}  {r['seconds']} s, tokens in {r['in']}, out {r['out']}, {len(r['text'].split())} words")


HELP = """

If you cannot start Chrome in your sandbox, pages are printed for you outside it. Write the file {home}/print-request.json: {{"page": "PAGE.html", "pdf": "OUT.pdf", "fonts": "FOLDER"}}, with
absolute paths inside your writable folders; "fonts" is optional. Within seconds the page is printed, with a PNG beside the PDF, the request disappears and {home}/print-answer.txt
holds the result. Delete nothing: files that are replaced go to {home}/replaced/, under names that show where they stood.
"""


def printer(home, dirs, stop):
    """Print the pages a helper asks for: HTML pages inside its own folders, nothing else."""
    request, answer = home / "print-request.json", home / "print-answer.txt"
    while not stop.wait(2):
        if not request.exists():
            continue
        try:
            d = json.loads(request.read_text())
            page, pdf = pathlib.Path(d["page"]).resolve(), pathlib.Path(d["pdf"]).resolve()
            if page.suffix != ".html" or pdf.suffix != ".pdf" or not all(any(p.is_relative_to(x) for x in dirs) for p in (page, pdf)):
                raise ValueError("page and pdf must be an .html and a .pdf inside the writable folders")
            printpage.print_page(page, pdf, d.get("fonts"))
            said = f"printed {pdf}"
        except (Exception, SystemExit) as e:
            said = f"not printed: {e}"
        request.unlink(missing_ok=True)
        answer.write_text(said + "\n")


def work(name, brief, folders, resume, effort):
    """A helper's job. If its family fails, the other one goes on with the answers so far."""
    session = name.with_name(name.name + ".session")
    notes = sorted(name.parent.glob(name.name + "-*.md"))
    dirs = [pathlib.Path(p).resolve() for p in folders]; home = dirs[0] if dirs else name.parent
    family, past = session.read_text().split() if resume else (models.NAMES[-1], None)
    earlier = "Answers given so far in this job:\n\n" + "\n".join(p.read_text() for p in notes) + "\n\n" if resume else ""
    stop = threading.Event(); helper = threading.Thread(target=printer, args=(home, dirs, stop), daemon=True)
    if dirs:
        brief += HELP.format(home=home)
        helper.start()
    try:
        r = models.turn(family, brief, home, session=past, write=dirs, helper=True, effort=effort)
    except RuntimeError:
        family = models.other(family)
        r = models.turn(family, earlier + brief, home, write=dirs, helper=True, effort=effort)
    finally:
        stop.set()
    session.write_text(f"{family} {r['session']}\n")
    report(name.with_name(f"{name.name}-{len(notes) + 1}.md"), r)


MARK = "\n[The figure to be designed stands here. Where the text describes it, it describes an earlier version.]\n"


def drop_design(t, label):
    """LaTeX without the float that holds \\label{label}, and without pointers to its parts in brackets."""
    if not label or label not in t:
        return t
    t = re.sub(r"\\begin\{(figure\*?|table\*?)\}.*?\\end\{\1\}", lambda m: MARK if "\\label{" + label + "}" in m.group(0) else m.group(0), t, flags=re.S)
    return re.sub(r"\s*\([^()]*\\[cC]?ref\{" + re.escape(label) + r"\}[^()]*\)", "", t)


def body(manuscript, main="main.tex", whole=False):
    """The files and the text in reading order, up to the bibliography or appendix; with whole, the appendix too."""
    root = pathlib.Path(manuscript)
    files, parts = {}, []
    commands = re.compile(r"\\(?:input|include)\s*\{([^}]+)\}|\\input\s+([^\s{}]+)|\\(?:bibliography\b|begin\s*\{thebibliography\}|appendix\b)")

    def read(name):
        path = pathlib.Path(name if name.endswith(".tex") else name + ".tex")
        t = re.sub(r"(\\.)|%.*", r"\1", (root / path).read_text())
        files[path] = t
        start = 0
        for m in commands.finditer(t):
            parts.append(t[start:m.start()])
            child = m[1] or m[2]
            if not child and whole:
                start = m.end()
                continue
            if not child or read(child):
                files[path] = t[:m.end() if child else m.start()]
                return True
            start = m.end()
        parts.append(t[start:])

    read(main)
    return files, "".join(parts)


def paper(manuscript, design=None, main="main.tex", whole=False):
    """The body, or the whole text, with captions, omitting the display under design."""
    _, t = body(manuscript, main, whole)
    title = re.search(r"\\(?:icml|acl)?title\{(.*?)\}", t, re.S)
    t = drop_design(t.split(r"\begin{document}", 1)[1], design)

    def floats(m):
        label = re.search(r"\\label\{([^}]+)\}", m.group(0)); cap = re.search(r"\\caption\{(.*?)\}\s*(?:\\label|\\vspace|\\end)", m.group(0), re.S)
        return f"\n[{m.group(1).strip('*').capitalize()} {label.group(1) if label else ''}: {cap.group(1).strip()}]\n" if cap else ""
    t = re.sub(r"\\begin\{(figure\*?|table\*?)\}.*?\\end\{\1\}", floats, t, flags=re.S)
    t = re.sub(r"~?\\cite[a-z]*\*?(?:\[[^]]*\])*\{[^}]*\}", "", t); t = re.sub(r"\\(?:label|vspace|vskip|printAffiliationsAndNotice)\*?\{[^}]*\}", "", t)
    t = re.sub(r"\n{3,}", "\n\n", t[t.index("\\begin{abstract}"):] if "\\begin{abstract}" in t else t).strip()
    return f"# {title.group(1).strip() if title else 'The paper'}\n\n{t}\n"


def picture(s):
    label, _, path = s.rpartition("=")
    return label or pathlib.Path(path).stem, path


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("family", choices=["work", *models.NAMES]); ap.add_argument("out"); ap.add_argument("ask")
    ap.add_argument("--image", nargs="*", default=[]); ap.add_argument("--read", nargs="*", default=[]); ap.add_argument("--effort", default="high")
    ap.add_argument("--write", nargs="+", default=[]); ap.add_argument("--on", action="store_true")
    a = ap.parse_args()
    out = pathlib.Path(a.out).resolve(); out.parent.mkdir(parents=True, exist_ok=True)
    text = pathlib.Path(a.ask).read_text()
    if a.family == "work":
        work(out, text, a.write, a.on, a.effort)
    else:
        report(out, ask(a.family, text, [picture(s) for s in a.image], a.read, a.effort))
