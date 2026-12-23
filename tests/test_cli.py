import io
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from notebook_linemap.cli import main

ROOT = Path(__file__).resolve().parents[1]


class CliTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.file = self.dir / "a #.ipynb"
        shutil.copy(ROOT / "examples/demo.ipynb", self.file)

    def call(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = main(list(map(str, argv)))
        return rc, out.getvalue(), err.getvalue()

    def test_locate(self):
        rc, report, _ = self.call(
            "locate", self.file, "--cell-id", "ex", "--row", 2, "--column", 5
        )
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(report)["region"]["startLine"], 22)
        self.assertEqual(self.call("locate", self.file, "--cell", 0, "--row", 1)[0], 2)

    def test_changed_input_is_not_published(self):
        def fake(cmd, **kw):
            self.assertEqual(kw["input"], self.file.read_bytes())
            self.file.write_text(self.file.read_text() + " ")
            return subprocess.CompletedProcess(cmd, 0, b"[]", b"")

        with patch("notebook_linemap.cli.subprocess.run", fake):
            rc, out, err = self.call("ruff", "--root", self.dir, self.file)
        self.assertEqual((rc, out), (2, ""))
        self.assertIn("changed while linting", err)

    def test_file_only_diagnostic_and_empty_result(self):
        for diag in [
            {"cell": None},
            {
                "cell": 9999,
                "location": {"row": 1, "column": 1},
                "end_location": {"row": 1, "column": 2},
            },
        ]:
            diag.update(code="test", message="test")
            with patch(
                "notebook_linemap.cli.subprocess.run",
                return_value=subprocess.CompletedProcess(
                    [], 1, json.dumps([diag]).encode(), b""
                ),
            ):
                rc, out, _ = self.call(
                    "ruff", "--root", self.dir, "--fail-on-findings", self.file
                )
            finding = json.loads(out)["runs"][0]["results"][0]
            self.assertEqual(rc, 1)
            self.assertNotIn("region", finding["locations"][0]["physicalLocation"])
            self.assertIn("locationNote", finding["properties"])

    def test_non_python_is_not_a_clean_report(self):
        doc = json.loads(self.file.read_bytes())
        doc["metadata"] = {"kernelspec": {"language": "R"}}
        self.file.write_text(json.dumps(doc))
        rc, out, err = self.call("ruff", "--root", self.dir, self.file)
        self.assertEqual((rc, out), (2, ""))
        self.assertIn("requires Python", err)

    def test_ambiguous_kernel_is_not_a_clean_report(self):
        for meta in (
            {"language_info": {"name": "Python"}},
            {"language_info": {"name": "PYTHON"}, "kernelspec": {"language": "python"}},
            {"kernelspec": {"name": "python3", "display_name": "Python 3"}},
        ):
            with self.subTest(meta=meta):
                doc = json.loads(self.file.read_bytes())
                doc["metadata"] = meta
                self.file.write_text(json.dumps(doc))
                rc, out, err = self.call("ruff", "--root", self.dir, self.file)
                self.assertEqual((rc, out), (2, ""))
                self.assertIn("requires Python", err)

    def test_unavailable_ruff(self):
        rc, out, _ = self.call(
            "ruff",
            "--executable",
            self.dir / "not-installed",
            "--root",
            self.dir,
            self.file,
        )
        self.assertEqual((rc, out), (2, ""))

    @unittest.skipUnless(
        os.environ.get("RUFF_BIN") or shutil.which("ruff"), "requires Ruff"
    )
    def test_case_preserved_for_notebook_frontend_and_per_file_policy(self):
        exe = os.environ.get("RUFF_BIN") or shutil.which("ruff")
        # With numeric execution_count the raw JSON is valid Python data. Wrong
        # frontend selection therefore returns a *clean* F821 result.
        data = json.loads(self.file.read_text())
        data["cells"][1]["execution_count"] = 3
        fixtures = self.dir / "fixtures"
        fixtures.mkdir()
        (self.dir / "ruff.toml").write_text(
            '[lint.per-file-ignores]\n"fixtures/skip.IpYnB" = ["F821"]\n'
        )
        for name, expected in (
            ("file.ipynb", 2),
            ("file.IPYNB", 2),
            ("file.IpYnB", 2),
            ("skip.IpYnB", 0),
        ):
            with self.subTest(name=name):
                path = fixtures / name
                path.write_text(json.dumps(data))
                rc, report, err = self.call(
                    "ruff",
                    "--select",
                    "F821",
                    "--root",
                    self.dir,
                    "--executable",
                    exe,
                    "--fail-on-findings",
                    path,
                )
                self.assertEqual(rc, int(expected > 0), err)
                run = json.loads(report)["runs"][0]
                self.assertEqual(
                    run["artifacts"][0]["location"]["uri"], "fixtures/" + name
                )
                findings = run["results"]
                self.assertEqual(
                    [item["properties"]["cell"] for item in findings], [2] * expected
                )
                self.assertEqual(
                    [item["message"]["text"] for item in findings],
                    ["Undefined name `oops`", "Undefined name `missing`"]
                    if expected
                    else [],
                )

    @unittest.skipUnless(
        os.environ.get("RUFF_BIN") or shutil.which("ruff"),
        "install Ruff or set RUFF_BIN",
    )
    def test_real_ruff(self):
        exe = os.environ.get("RUFF_BIN") or shutil.which("ruff")
        # Extension remapping in TOML was added after Ruff 0.14.
        supports_ext = (
            subprocess.run(
                [exe, "config", "extension"], capture_output=True, check=False
            ).returncode
            == 0
        )
        (self.dir / "ruff.toml").write_text(
            'force-exclude = true\nextend-exclude = ["*.ipynb"]\nfix-only = true\n'
            + ('extension = { ipynb = "python" }\n' if supports_ext else "")
        )
        rc, out, err = self.call(
            "ruff",
            "--select",
            "F821",
            "--executable",
            exe,
            "--root",
            self.dir,
            self.file,
        )
        self.assertEqual(rc, 0, err)
        run = json.loads(out)["runs"][0]
        self.assertEqual(run["columnKind"], "unicodeCodePoints")
        self.assertEqual(run["artifacts"][0]["location"]["uri"], "a%20%23.ipynb")
        hits = []
        for result in run["results"]:
            r = result["locations"][0]["physicalLocation"]["region"]
            hits.append(
                self.file.read_text().splitlines()[r["startLine"] - 1][
                    r["startColumn"] - 1 : r["endColumn"] - 1
                ]
            )
        self.assertEqual(hits, ["oops", "missing"])
