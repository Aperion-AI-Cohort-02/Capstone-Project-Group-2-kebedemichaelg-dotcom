"""Copy only the known SQLite files to a NEW Layout B directory; never open sources for writing."""
import argparse, sqlite3
from contextlib import closing
from pathlib import Path

FILES=("tickets.sqlite","manager-reviews.sqlite","invoice-ledger.sqlite","inspections.sqlite","catalog.sqlite","documents.sqlite")

def copy(source, destination):
    source,destination=Path(source).resolve(),Path(destination).resolve()
    if not source.is_dir() or destination.exists() or destination.is_relative_to(source):
        raise ValueError("Use an existing source and a new destination outside it.")
    destination.mkdir(parents=True,exist_ok=False)
    totals={}
    for name in FILES:
        old=(source/name).resolve()
        if old.parent!=source:
            raise ValueError("A source database points outside the selected directory.")
        if not old.is_file():
            continue
        with closing(sqlite3.connect(old.as_uri()+"?mode=ro",uri=True)) as original, closing(sqlite3.connect(destination/name)) as clone:
            original.backup(clone)
            assert clone.execute("PRAGMA quick_check").fetchone()[0]=="ok"
            tables=[r[0] for r in clone.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
            totals[name]=len(tables)
    return totals

if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("source")
    cli.add_argument("destination")
    args=cli.parse_args()
    for name,count in copy(args.source,args.destination).items():
        print(name,count,"tables")
