import io
import json
import os
import shutil
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from notebook_linemap import MappingError, NotebookMap
from notebook_linemap.baseline import compare
from notebook_linemap.cli import main


def notebook(ids, codes, **opts):
    return json.dumps(
        {
            "nbformat": 4,
            "nbformat_minor": 5,
            "metadata": {},
            "cells": [
                {
                    "id": ident,
                    "cell_type": "code",
                    "source": code,
                    "outputs": [],
                    "execution_count": None,
                    "metadata": {},
                }
                for ident, code in zip(ids, codes)
            ],
        },
        **opts,
    ).encode()


def hit(cell=1, message="undefined", code="F821"):
    return {
        "cell": cell,
        "code": code,
        "severity": "error",
        "message": message,
        "location": {"row": 1, "column": 1},
        "end_location": {"row": 1, "column": 3},
    }


class TestMatching(unittest.TestCase):
    def test_legacy_positional_scope(self):
        def book(cells, output=None):
            return NotebookMap(
                json.dumps(
                    {
                        "nbformat": 4,
                        "cells": [
                            {
                                "cell_type": kind,
                                "source": source,
                                "outputs": output or [],
                            }
                            for kind, source in cells
                        ],
                    }
                ).encode()
            )

        cells = [("markdown", "title"), ("code", "oops"), ("code", "okay")]
        before, cleared = book(cells, ["some old output"]), book(cells)
        self.assertEqual(
            [x[0] for x in compare(before, [hit(2)], cleared, [hit(2), hit(2)])],
            ["matched", "new_observation"],
        )
        for changed, after_cell in [
            (cells[::-1], 2),
            ([("markdown", "edited"), *cells[1:]], 2),
            ([cells[0], ("markdown", "oops"), cells[2]], 2),
            ([cells[0], cells[1]], 2),
            ([*cells, ("code", "added")], 2),
        ]:
            self.assertEqual(
                compare(before, [hit(2)], book(changed), [hit(after_cell)])[0][0],
                "needs_review",
            )
        for cells2 in [
            [("code", "oops"), ("code", "oops")],
            [("markdown", "oops"), ("code", "oops")],
            [("custom-cell", "some"), ("code", "oops")],
        ]:
            b = book(cells2)
            self.assertEqual(compare(b, [hit(2)], b, [hit(2)])[0][0], "needs_review")

    def test_multiset(self):
        book = NotebookMap(notebook(["ok"], ["oops"]))
        states = compare(book, [hit()], book, [hit(), hit()])
        self.assertEqual([v[0] for v in states], ["matched", "new_observation"])

    def test_duplicate_anchors_are_not_matched(self):
        book = NotebookMap(notebook(["dup", "dup"], ["oops", "oops"]))
        self.assertEqual(compare(book, [hit()], book, [hit(2)])[0][0], "needs_review")

    def test_changed_cell_needs_review_for_identical_message(self):
        old = NotebookMap(notebook(["ok"], ["ab"]))
        new = NotebookMap(notebook(["ok"], ["abcd"]))
        self.assertEqual(compare(old, [hit()], new, [hit()])[0][0], "needs_review")

    def test_missing_source_identity_new_message(self):
        old = NotebookMap(notebook(["a"], ["abc"]))
        new = NotebookMap(notebook(["b"], ["abc"]))
        self.assertEqual(compare(old, [], new, [hit()])[0][0], "new_observation")

    def test_broken_baseline_prevents_comparison(self):
        book = NotebookMap(notebook(["ok"], ["abcd"]))
        for d in [hit(None), hit(code="invalid-syntax"), hit(code=None)]:
            with self.assertRaises(MappingError):
                compare(book, [d], book, [])


@unittest.skipUnless(os.getenv("RUFF_BIN") or shutil.which("ruff"), "requires Ruff")
class TestDeltaCLI(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.root = Path(t.name)
        self.base = self.root / "before.ipynb"
        self.head = self.root / "after.ipynb"
        self.exe = os.getenv("RUFF_BIN") or shutil.which("ruff")

    def delta(self, *extra):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = main(
                [
                    "ruff-delta",
                    "--root",
                    str(self.root),
                    "--base",
                    str(self.base),
                    "--executable",
                    self.exe,
                    "--select",
                    "F821",
                    "--fail-on-findings",
                    *extra,
                    str(self.head),
                ]
            )
        return (
            rc,
            (json.loads(out.getvalue())["runs"][0] if out.getvalue() else None),
            err.getvalue(),
        )

    def test_cross_cell_and_serialization_only(self):
        ids = ["a", "b", "c"]
        self.base.write_bytes(
            notebook(ids, ["x=1", "print(x)", "print(oops)"], indent=1)
        )
        self.head.write_bytes(
            notebook(ids, ["x=1", "print(x)", "print(oops)"], indent=2)
        )
        rc, run, err = self.delta()
        self.assertEqual(rc, 0, err)
        self.assertEqual(run["results"], [])
        rc, run, err = self.delta("--include-matched")
        self.assertEqual(rc, 0, err)
        self.assertEqual(run["results"][0]["baselineState"], "unchanged")
        self.head.write_bytes(
            notebook(ids, ["z=1", "print(x)", "print(oops)"], indent=2)
        )
        rc, run, err = self.delta()
        self.assertEqual(rc, 1, err)
        self.assertEqual(run["properties"]["notebookComparison"]["matched"], 1)
        (finding,) = run["results"]
        self.assertEqual(
            (finding["baselineState"], finding["message"]["text"]),
            ("new", "Undefined name `x`"),
        )

    def test_same_count_swap(self):
        ids = ["a", "b"]
        self.base.write_bytes(notebook(ids, ["print(oops)", "print(1)"]))
        self.head.write_bytes(notebook(ids, ["print(1)", "print(oops)"]))
        rc, run, err = self.delta()
        self.assertEqual(rc, 1, err)
        (f,) = run["results"]
        self.assertEqual(f["properties"]["comparison"], "needs_review")
        self.assertNotIn("baselineState", f)

    def test_one_lint_configuration(self):
        # 'before' has its own per-file ignore, which must not mask historical observations.
        (self.root / "ruff.toml").write_text(
            '[lint.per-file-ignores]\n"before.ipynb" = ["F821"]\n'
        )
        nb = notebook(["a"], ["print(x)"])
        self.base.write_bytes(nb)
        self.head.write_bytes(nb)
        rc, run, err = self.delta()
        self.assertEqual(rc, 0, err)
        self.assertEqual(run["properties"]["notebookComparison"]["baseFindings"], 1)

    def test_baseline_equals_head(self):
        self.head.write_bytes(notebook(["a"], ["print(x)"]))
        self.base = self.head
        rc, run, err = self.delta()
        self.assertEqual((rc, run), (2, None))
        self.assertIn("different", err)
