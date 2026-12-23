import io
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from notebook_linemap.cli import main
from notebook_linemap.repo import pairs


def nb(cells):
    return json.dumps(
        {
            "nbformat": 4,
            "nbformat_minor": 5,
            "metadata": {},
            "cells": [
                {
                    "id": name,
                    "source": src,
                    "cell_type": "code",
                    "execution_count": None,
                    "outputs": [],
                    "metadata": {},
                }
                for name, src in cells
            ],
        },
        indent=1,
    )


def cmd(cwd, *args):
    return (
        subprocess.check_output(
            ["git", "-C", str(cwd), *map(str, args)], stderr=subprocess.PIPE
        )
        .decode()
        .strip()
    )


class PairTests(unittest.TestCase):
    def test_duplicate_blob_renames_are_not_inferred(self):
        self.assertCountEqual(
            pairs({"a": "x", "b": "x"}, {"c": "x", "d": "x"}),
            [
                ("a", None, "removed"),
                ("b", None, "removed"),
                (None, "c", "unpaired_addition"),
                (None, "d", "unpaired_addition"),
            ],
        )

    def test_retained_copy_precludes_pairing(self):
        out = pairs({"a": "x", "b": "x"}, {"b": "x", "c": "x"})
        self.assertIn((None, "c", "unpaired_addition"), out)
        self.assertNotIn(("a", "c", "unique_identical_blob_move"), out)


@unittest.skipUnless(
    os.name == "posix"
    and shutil.which("git")
    and (os.getenv("RUFF_BIN") or shutil.which("ruff")),
    "requires POSIX, Git and Ruff",
)
class RepoCLI(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.repo = self.tmp / "repo"
        self.repo.mkdir()
        self.exe = os.getenv("RUFF_BIN") or shutil.which("ruff")
        cmd(self.repo, "init", "-q")
        cmd(self.repo, "config", "user.name", "Fixture")
        cmd(self.repo, "config", "user.email", "test@example.invalid")
        try:
            cmd(self.repo, "--no-lazy-fetch", "version")
        except subprocess.CalledProcessError:
            self.skipTest("Git lacks --no-lazy-fetch")

    def edit(self, filename, text):
        p = self.repo / filename
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)

    def commit(self):
        cmd(self.repo, "add", "-A")
        cmd(self.repo, "commit", "-qm", "snapshot")
        return cmd(self.repo, "rev-parse", "HEAD")

    def call(self, a, b, *opts, repo=None):
        o, e = io.StringIO(), io.StringIO()
        with redirect_stdout(o), redirect_stderr(e):
            rc = main(
                [
                    "git-delta",
                    "--repo",
                    str(repo or self.repo),
                    "--base",
                    a,
                    "--head",
                    b,
                    "--executable",
                    self.exe,
                    "--fail-on-findings",
                    *opts,
                ]
            )
        run = json.loads(o.getvalue())["runs"][0] if o.getvalue() else None
        return rc, run, e.getvalue()

    def test_uppercase_notebook_is_not_clean_after_definition_removed(self):
        path = "nested/work.IPYNB"
        self.edit(
            path, nb([("definition", "x=1"), ("expr", "print(x)")]).replace("null", "3")
        )
        base = self.commit()
        self.edit(path, nb([("expr", "print(x)")]).replace("null", "3"))
        head = self.commit()
        rc, run, err = self.call(base, head, "--isolated")
        self.assertEqual(rc, 1, err)
        self.assertEqual(len(run["results"]), 1)
        hit = run["results"][0]
        self.assertEqual(
            (hit["ruleId"], hit["message"]["text"], hit["properties"]["cell"]),
            ("F821", "Undefined name `x`", 1),
        )

    def test_bare_immutable_not_dirty_filters_hooks_env(self):
        file = "deep space/#work.ipynb"
        self.edit(
            file, nb([("intro", "x=1"), ("use", "print(x)"), ("old", "print(oops)")])
        )
        self.edit(".gitattributes", "*.ipynb filter=demo diff=demo\n")
        a = self.commit()
        self.edit(
            file, nb([("intro", "z=1"), ("use", "print(x)"), ("old", "print(oops)")])
        )
        b = self.commit()
        bare = self.tmp / "bare.git"
        cmd(self.repo, "clone", "--quiet", "--bare", str(self.repo), str(bare))
        marker = self.tmp / "called"
        script = f"touch {shlex.quote(str(marker))}; cat"
        cmd(bare, "config", "filter.demo.smudge", script)
        cmd(bare, "config", "filter.demo.clean", script)
        cmd(bare, "config", "diff.demo.command", script)
        cmd(bare, "config", "diff.demo.textconv", script)
        cmd(bare, "config", "diff.external", script)
        self.edit(file, "not even JSON")
        self.edit("ruff.toml", 'extend="/not-readable"')
        output = self.tmp / "ambient-output"
        with patch.dict(
            os.environ, {"RUFF_OUTPUT_FILE": str(output), "GIT_EXTERNAL_DIFF": script}
        ):
            rc, run, err = self.call(a, b, "--isolated", repo=bare)
        self.assertEqual(rc, 1, err)
        self.assertFalse(marker.exists())
        self.assertFalse(output.exists())
        (f,) = run["results"]
        self.assertEqual(f["message"]["text"], "Undefined name `x`")
        self.assertEqual(
            f["locations"][0]["physicalLocation"]["artifactLocation"]["uri"],
            "deep%20space/%23work.ipynb",
        )
        summary = run["properties"]["gitComparison"]
        self.assertEqual(
            (summary["baseCommit"], summary["headCommit"], summary["lintRuns"]),
            (a, b, 2),
        )
        self.assertEqual(summary["dispositions"], {"new_observation": 1, "matched": 1})
        self.assertEqual(self.call(a, b, "--isolated")[1]["results"], run["results"])

    @unittest.skipUnless(sys.version_info >= (3, 11), "TOML support")
    def test_policy_only_rechecks_unchanged_notebook(self):
        self.edit("nested/nb.ipynb", nb([("use", "print(magic)")]))
        self.edit("ruff.toml", 'builtins=["magic"]\n')
        a = self.commit()
        self.edit("ruff.toml", "builtins=[]\n")
        b = self.commit()
        rc, r, err = self.call(a, b, "--policy-file", "ruff.toml")
        self.assertEqual(rc, 0, err)
        summary = r["properties"]["gitComparison"]
        self.assertTrue(summary["selectedPolicyChanged"])
        self.assertEqual(summary["lintRuns"], 0)
        rc, r, err = self.call(
            a, b, "--policy-file", "ruff.toml", "--policy-revisions", "each"
        )
        self.assertEqual(rc, 1, err)
        self.assertEqual(r["properties"]["gitComparison"]["lintRuns"], 2)
        (f,) = r["results"]
        self.assertEqual(f["properties"]["comparison"], "new_observation")

    @unittest.skipUnless(sys.version_info >= (3, 11), "TOML support")
    def test_rename_and_per_file_policy(self):
        self.edit("tutorial/old/book.ipynb", nb([("a", "print(oops)")]))
        self.edit(
            "ruff.toml", '[lint.per-file-ignores]\n"tutorial/old/*.ipynb"=["F821"]\n'
        )
        a = self.commit()
        src = self.repo / "tutorial/old/book.ipynb"
        dst = self.repo / "tutorial/new/book.ipynb"
        dst.parent.mkdir()
        src.rename(dst)
        b = self.commit()
        rc, r, err = self.call(a, b, "--policy-file", "ruff.toml")
        self.assertEqual(rc, 1, err)
        summary = r["properties"]["gitComparison"]
        (entry,) = summary["paths"]
        self.assertEqual(
            (entry["pairing"], entry["baselineFindings"], entry["headFindings"]),
            ("unique_identical_blob_move", 0, 1),
        )

    @unittest.skipUnless(sys.version_info >= (3, 11), "TOML support")
    def test_unsupported_or_invalid_policy_never_green(self):
        self.edit("demo.ipynb", nb([("a", "pass")]))
        scripts = [
            'extend="other.toml"\n',
            'target-version="invalid"\n',
            '[lint.per-file-ignores]\n"../outside/*.ipynb"=["F821"]\n',
        ]
        for content in scripts:
            self.edit("ruff.toml", content)
            snap = self.commit()
            rc, r, err = self.call(snap, snap, "--policy-file", "ruff.toml")
            self.assertEqual((rc, r), (2, None), err)

    def test_unpaired_addition_and_removed_path(self):
        self.edit("a.ipynb", nb([("a", "print(unknown)")]))
        a = self.commit()
        (self.repo / "a.ipynb").unlink()
        self.edit("b.ipynb", nb([("b", "print(unknown)")]))
        b = self.commit()
        rc, r, err = self.call(a, b, "--isolated")
        self.assertEqual(rc, 1, err)
        (f,) = r["results"]
        self.assertEqual(f["properties"]["comparison"], "needs_review")
        rows = r["properties"]["gitComparison"]["paths"]
        self.assertIn("removed_path_not_linted", [x["coverage"] for x in rows])

    def test_include_matched_and_unsupported_rules(self):
        self.edit("a.ipynb", nb([("ok", "print(oops)")]))
        a = self.commit()
        rc, r, err = self.call(a, a, "--isolated", "--include-matched")
        self.assertEqual(rc, 0, err)
        self.assertEqual(len(r["results"]), 1)
        self.assertEqual(self.call(a, a, "--isolated", "--select", "ALL")[0], 2)

    def test_absent_blob_cannot_be_reported_as_clean(self):
        self.edit("README", "baseline")
        a = self.commit()
        fake = "1" * len(a)
        data = f"100644 blob {fake}\tmissing.ipynb\n".encode()
        tree_id = (
            subprocess.check_output(
                ["git", "-C", str(self.repo), "mktree", "--missing"], input=data
            )
            .decode()
            .strip()
        )
        b = cmd(
            self.repo,
            "commit-tree",
            tree_id,
            "-p",
            a,
            "-m",
            "unavailable object fixture",
        )
        rc, r, err = self.call(a, b, "--isolated")
        self.assertEqual((rc, r), (2, None))
        self.assertIn("git:", err)

    def test_only_local_refs(self):
        self.edit("a.ipynb", nb([("ok", "pass")]))
        a = self.commit()
        self.assertEqual(self.call("wrong-commit", a, "--isolated")[:2], (2, None))
