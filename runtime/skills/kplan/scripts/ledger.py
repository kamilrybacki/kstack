"""Local task ledger. Python 3.10+, standard library only."""
import argparse
import sqlite3
from pathlib import Path


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", type=Path, default=Path(".kstack/ledger.sqlite3"))
    commands = parser.add_subparsers(dest="action", required=True)
    for action in ("list", "add", "claim", "release", "note", "finish"):
        sub = commands.add_parser(action)
        if action != "list":
            sub.add_argument("id")
        if action not in ("list", "claim"):
            sub.add_argument("text")
        if action == "add":
            sub.add_argument("depends", nargs="*")
    args = parser.parse_args()
    if any(not item.strip() for item in (getattr(args, "id", "-"), getattr(args, "text", "-"))):
        parser.error("blank id or text")
    if args.action != "add" and not args.db.is_file():
        parser.error("missing ledger")
    args.db.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(args.db) as db:
        db.executescript("""
        PRAGMA foreign_keys=ON;
        BEGIN IMMEDIATE;
        CREATE TABLE IF NOT EXISTS task(id TEXT PRIMARY KEY, title TEXT, state TEXT);
        CREATE TABLE IF NOT EXISTS edge(child TEXT REFERENCES task, parent TEXT REFERENCES task,
            PRIMARY KEY(child,parent), CHECK(child<>parent));
        CREATE TABLE IF NOT EXISTS event(id TEXT REFERENCES task, action TEXT, note TEXT,
            stamp TEXT DEFAULT CURRENT_TIMESTAMP);
        """)
        if args.action == "list":
            for row in db.execute("""SELECT id,state,title,coalesce(group_concat(parent),'-')
                FROM task LEFT JOIN edge ON child=id GROUP BY id ORDER BY id"""):
                print(*row, sep=" | ")
            for row in db.execute("SELECT stamp,id,action,note FROM event ORDER BY rowid"):
                print(*row, sep=" | ")
            return
        key = args.id
        if args.action == "add":
            db.execute("INSERT INTO task VALUES (?,?,'open')", (key, args.text))
            db.executemany("INSERT INTO edge VALUES (?,?)", [(key, p) for p in args.depends])
        elif args.action != "note":
            old, new = {"claim": ("open", "active"), "release": ("active", "open"),
                        "finish": ("active", "done")}[args.action]
            changed = db.execute("""UPDATE task SET state=? WHERE id=? AND state=?
                AND NOT EXISTS (SELECT 1 FROM edge JOIN task p ON parent=p.id
                                WHERE child=? AND p.state!='done')""", (new, key, old, key))
            if not changed.rowcount:
                parser.error("unknown task, wrong state or unfinished dependency")
        db.execute("INSERT INTO event(id,action,note) VALUES (?,?,?)",
                   (key, args.action, getattr(args, "text", "")))


if __name__ == "__main__":
    try:
        main()
    except sqlite3.Error as error:
        raise SystemExit(str(error))

