import contextlib
import hashlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from notebook_linemap import MappingError, NotebookMap, SourceRange
from notebook_linemap.cli import main


class RawLinesTests(unittest.TestCase):
    def setUp(self):
        # Physical lines 4 and 5 are source strings; line 6 is metadata.
        self.raw = (
            b"{\r\n"
            b'"nbformat":4,\r\n'
            b'"cells":[{"id":"a","source":[\r\n'
            b'"a\\n",\r\n'
            b'"\\ud83d\\ude00b"\r\n'
            b'],"metadata":{"source":"decoy"}},\r\n'
            b'{"id":"b","source":"xy"}]}'
        )

    def test_lines_and_escapes(self):
        m = NotebookMap(self.raw)
        self.assertEqual(m.source_at_raw_lines(4), [SourceRange(1, 0, 2)])
        self.assertEqual(m.source_at_raw_lines(5), [SourceRange(1, 2, 4)])
        self.assertEqual(m.source_at_raw_lines(4, 5), [SourceRange(1, 0, 4)])
        self.assertEqual(m.source_at_raw_lines(6), [])
        self.assertEqual(m.source_at_raw_lines(7), [SourceRange(2, 0, 2)])
        self.assertEqual(m.cells[0].source, "a\n😀b")

    def test_multiple_cells_on_same_raw_line(self):
        raw = b'{"nbformat":4,"cells":[{"source":"ab"},{"source":["cd","ef"]},{"source":[]}]}'
        self.assertEqual(
            NotebookMap(raw).source_at_raw_lines(1),
            [SourceRange(1, 0, 2), SourceRange(2, 0, 4)],
        )

    def test_invalid_ranges(self):
        m = NotebookMap(self.raw)
        for a, b in [(0, 1), (2, 1), (1, 100), (True, 1), (1, False), (1.0, 2)]:
            with self.subTest(a=a, b=b), self.assertRaises(MappingError):
                m.source_at_raw_lines(a, b)

    def test_git_line_boundaries(self):
        for ending in (b"\n", b"\r\n"):
            raw = b'{"nbformat":4,"cells":[{"source":"x"}]}' + ending
            m = NotebookMap(raw)
            self.assertEqual(m.source_at_raw_lines(1), [SourceRange(1, 0, 1)])
            with self.assertRaises(MappingError):
                m.source_at_raw_lines(2)
        # A bare CR is whitespace, not a Git line separator.
        m = NotebookMap(b'{"nbformat":4,\r"cells":[{"source":"x"}]}')
        self.assertEqual(m.source_at_raw_lines(1), [SourceRange(1, 0, 1)])
        with self.assertRaises(MappingError):
            m.source_at_raw_lines(2)

    def test_cli_revision_and_no_partial_output(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "x.ipynb"
            p.write_bytes(self.raw)
            digest = hashlib.sha256(self.raw).hexdigest()
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                rc = main(
                    ["raw-lines", str(p), "--start-line", "5", "--sha256", digest]
                )
            self.assertEqual(rc, 0, err.getvalue())
            result = json.loads(out.getvalue())
            self.assertEqual(
                result["ranges"],
                [{"cell": 1, "id": "a", "startOffset": 2, "endOffset": 4}],
            )
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                rc = main(
                    ["raw-lines", str(p), "--start-line", "5", "--sha256", "0" * 64]
                )
            self.assertEqual((rc, out.getvalue()), (2, ""))
            self.assertIn("SHA-256", err.getvalue())


if __name__ == "__main__":
    unittest.main()
