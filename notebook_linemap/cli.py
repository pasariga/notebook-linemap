"""Read-only notebook coordinate and lint-report CLI."""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
from pathlib import Path
from urllib.parse import quote

from .core import MappingError, NotebookMap, Point


def _digest(raw):
    return hashlib.sha256(raw).hexdigest()


def coords(start, end):
    return {
        "startLine": start.line,
        "startColumn": start.column,
        "endLine": end.line,
        "endColumn": end.column,
    }


def locate(args):
    raw = args.notebook.read_bytes()
    m = NotebookMap(raw)
    cell = args.cell if args.cell is not None else m.by_id(args.cell_id)
    start = Point(args.row, args.column)
    if (args.end_row is None) != (args.end_column is None):
        raise MappingError("provide both --end-row and --end-column")
    end = None if args.end_row is None else Point(args.end_row, args.end_column)
    a, b = m.region(cell, start, end, unit=args.unit)
    return {
        "cell": cell,
        "id": m.cells[cell - 1].id,
        "sha256": _digest(raw),
        "columnKind": "unicodeCodePoints",
        "region": coords(a, b),
    }, 0


def raw_lines(args):
    raw = args.notebook.read_bytes()
    digest = _digest(raw)
    if args.sha256 is not None and args.sha256.lower() != digest:
        raise MappingError("notebook SHA-256 does not match the requested revision")
    mapping = NotebookMap(raw)
    ranges = mapping.source_at_raw_lines(args.start_line, args.end_line)
    return {
        "sha256": digest,
        "offsetUnit": "unicodeCodePoints",
        "ranges": [
            {
                "cell": r.cell,
                "id": mapping.cells[r.cell - 1].id,
                "startOffset": r.start,
                "endOffset": r.end,
            }
            for r in ranges
        ],
    }, 0


def run_ruff(args):
    root = args.root.resolve(strict=True)
    artifacts = []
    results = []
    seen = {}
    rules = {}
    for notebook in args.notebooks:
        p = notebook.resolve(strict=True)
        if p in seen:
            continue
        if p.suffix.lower() != ".ipynb" or not p.is_relative_to(root):
            raise MappingError(f"expected an .ipynb under --root: {notebook}")
        raw = p.read_bytes()
        seen[p] = _digest(raw)
        nm = NotebookMap(raw)
        if nm.has_language_metadata and (
            not nm.languages or any(name != "python" for name in nm.languages)
        ):
            raise MappingError(
                f"Ruff adapter requires Python notebook metadata: {p.name}"
            )
        uri = quote(p.relative_to(root).as_posix(), safe="/")
        art_index = len(artifacts)
        artifacts.append({"location": {"uri": uri}, "hashes": {"sha-256": seen[p]}})
        command = [
            args.executable,
            "check",
            "--no-cache",
            "--no-fix",
            "--no-fix-only",
            "--no-force-exclude",
            "--extension",
            f"{p.suffix[1:]}:ipynb",
            "--output-format=json",
            "--stdin-filename",
            str(p),
        ]
        if args.select:
            command += ["--select", args.select]
        cmd = subprocess.run(
            command + ["-"], input=raw, capture_output=True, check=False
        )
        if cmd.stderr:
            sys.stderr.write(cmd.stderr.decode("utf-8", errors="replace"))
        if cmd.returncode not in (0, 1):
            raise MappingError(f"Ruff failed (exit {cmd.returncode}) for {p.name}")
        items = json.loads(cmd.stdout)
        if not isinstance(items, list) or (not items and cmd.returncode == 1):
            raise MappingError("unexpected Ruff JSON result")
        for d in items:
            cell = d.get("cell")
            physical = {"artifactLocation": {"uri": uri, "index": art_index}}
            msg = d["message"]
            props = {}
            if cell is not None:
                try:
                    start = Point(d["location"]["row"], d["location"]["column"])
                    end = Point(d["end_location"]["row"], d["end_location"]["column"])
                    props.update(cell=cell, cellRow=start.line, cellColumn=start.column)
                    a, b = nm.region(cell, start, end)
                    physical["region"] = coords(a, b)
                except (MappingError, KeyError, TypeError) as exc:
                    props["locationNote"] = f"file only: {exc}"
            else:
                props["locationNote"] = "file only: no cell coordinate supplied by Ruff"
            code = d.get("code") or "ruff"
            rule = rules.setdefault(code, {"id": code})
            if d.get("url"):
                rule["helpUri"] = d["url"]
            level = {"error": "error", "warning": "warning", "info": "note"}.get(
                d.get("severity"), "warning"
            )
            results.append(
                {
                    "ruleId": code,
                    "level": level,
                    "message": {"text": msg},
                    "locations": [{"physicalLocation": physical}],
                    "properties": props,
                }
            )
    # Never combine findings for one snapshot with coordinates from another.
    for p, digest in seen.items():
        if _digest(p.read_bytes()) != digest:
            raise MappingError(f"file changed while linting: {p}")
    return {
        "version": "2.1.0",
        "$schema": "https://json.schemastore.org/sarif-2.1.0.json",
        "runs": [
            {
                "tool": {
                    "driver": {
                        "name": "Ruff via notebook-linemap",
                        "informationUri": "https://docs.astral.sh/ruff/",
                        "rules": list(rules.values()),
                    }
                },
                "columnKind": "unicodeCodePoints",
                "artifacts": artifacts,
                "results": results,
            }
        ],
    }, int(bool(results) and args.fail_on_findings)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="notebook-linemap", description=__doc__)
    subs = parser.add_subparsers(dest="command", required=True)
    loc = subs.add_parser(
        "locate", help="map a cell coordinate to its JSON source location"
    )
    loc.add_argument("notebook", type=Path)
    cg = loc.add_mutually_exclusive_group(required=True)
    cg.add_argument(
        "--cell", type=int, help="one-based, including Markdown and raw cells"
    )
    cg.add_argument("--cell-id", help="unique notebook cell ID")
    loc.add_argument("--row", type=int, required=True)
    loc.add_argument("--column", type=int, default=1)
    loc.add_argument("--end-row", type=int)
    loc.add_argument("--end-column", type=int)
    loc.add_argument("--unit", choices=["codepoint", "utf16"], default="codepoint")
    loc.set_defaults(func=locate)
    rev = subs.add_parser(
        "raw-lines", help="map physical JSON lines to cell source offsets"
    )
    rev.add_argument("notebook", type=Path)
    rev.add_argument("--start-line", type=int, required=True)
    rev.add_argument("--end-line", type=int, help="inclusive; defaults to start line")
    rev.add_argument("--sha256", help="require this exact notebook SHA-256")
    rev.set_defaults(func=raw_lines)
    rr = subs.add_parser(
        "ruff", help="lint explicit notebooks on stdin and emit raw-file SARIF"
    )
    rr.add_argument("notebooks", nargs="+", type=Path)
    rr.add_argument(
        "--root", type=Path, default=Path.cwd(), help="root for relative SARIF URIs"
    )
    rr.add_argument("--select", help="Ruff's comma-separated rule selectors")
    rr.add_argument("--executable", default="ruff", help="installed Ruff executable")
    rr.add_argument("--fail-on-findings", action="store_true")
    rr.set_defaults(func=run_ruff)
    args = parser.parse_args(argv)
    try:
        report, status = args.func(args)
    except (ValueError, OSError, RecursionError, KeyError, TypeError) as exc:
        print(f"notebook-linemap: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2, ensure_ascii=True))
    return status
