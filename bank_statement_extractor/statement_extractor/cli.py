"""Command line: python -m statement_extractor extract <file> | serve | gui"""
from __future__ import annotations

import argparse
import os
import sys

from . import __version__
from .export import write_csv, write_xlsx
from .pipeline import extract_statement
from .sanitize import sanitize_transaction


def _progress(i, n, msg):
    print(f"  [{i}/{n}] {msg}", flush=True)


def cmd_extract(a):
    out = a.output or os.path.join(os.path.dirname(os.path.abspath(a.file)), "output")
    os.makedirs(out, exist_ok=True)
    print(f"Reading {a.file} ...")
    res = extract_statement(a.file, progress=_progress, want_images=False)
    txs = [sanitize_transaction(t) for t in res.transactions] if a.sanitize else res.transactions
    stem = a.name or "extracted_transactions"
    xlsx, csvp = os.path.join(out, stem + ".xlsx"), os.path.join(out, stem + ".csv")
    write_xlsx(xlsx, txs, res.meta, "(sanitized sample)" if a.sanitize else os.path.basename(a.file))
    write_csv(csvp, txs)
    counts = {}
    for t in res.transactions:
        counts[t.status] = counts.get(t.status, 0) + 1
    print(f"\n{len(txs)} transactions in {res.meta['seconds']} s -> {counts}\nExcel: {xlsx}\nCSV:   {csvp}")


def cmd_serve(a):
    import uvicorn
    import threading
    import webbrowser
    url = f"http://127.0.0.1:{a.port}"
    if not a.no_browser:
        threading.Timer(1.5, lambda: webbrowser.open(url)).start()
    print(f"Statement extractor running at {url}  (press Ctrl+C to stop)")
    uvicorn.run("statement_extractor.webapp:app", host="127.0.0.1", port=a.port, log_level="warning")


def main(argv=None):
    ap = argparse.ArgumentParser(prog="statement_extractor", description="Bank statement description parser and transaction extractor")
    ap.add_argument("--version", action="version", version=__version__)
    sub = ap.add_subparsers(dest="cmd")
    e = sub.add_parser("extract", help="extract a PDF/Excel statement to Excel + CSV")
    e.add_argument("file")
    e.add_argument("-o", "--output", help="output folder (default: ./output next to the file)")
    e.add_argument("--name", help="base file name for the outputs")
    e.add_argument("--sanitize", action="store_true", help="replace names/identifiers with fake values (for sharing)")
    e.set_defaults(fn=cmd_extract)
    s = sub.add_parser("serve", help="start the local review screen in your browser")
    s.add_argument("--port", type=int, default=8765)
    s.add_argument("--no-browser", action="store_true")
    s.set_defaults(fn=cmd_serve)
    a = ap.parse_args(argv)
    if not getattr(a, "fn", None):
        a = ap.parse_args(["serve"])
    try:
        a.fn(a)
    except Exception as exc:           # friendly message instead of a traceback for end users
        print(f"\nERROR: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
