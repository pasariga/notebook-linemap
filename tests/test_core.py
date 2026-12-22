import json
import random
import unittest

from notebook_linemap import MappingError, NotebookMap, Point


def notebook(source, *, ascii=True, indent=2):
    obj = {
        "metadata": {"source": "duplicate marker"},
        "nbformat_minor": 5,
        "nbformat": 4,
        "cells": [
            {
                "cell_type": "markdown",
                "id": "A",
                "metadata": {},
                "source": "irrelevant",
            },
            {
                "metadata": {"nested": {"source": "marker"}},
                "id": "B",
                "outputs": [{"text": "marker"}],
                "source": source,
                "cell_type": "code",
                "execution_count": None,
            },
        ],
    }
    return json.dumps(obj, indent=indent, ensure_ascii=ascii)


def excerpt(raw, a, b):
    # Convert physical one-based coordinates to a slice without consulting the mapper.
    lines = raw.splitlines(keepends=True)
    index = lambda p: sum(len(s) for s in lines[: p.line - 1]) + p.column - 1
    return raw[index(a) : index(b)]


class MapperTests(unittest.TestCase):
    def test_ambiguous_id(self):
        m = NotebookMap(notebook("a").replace('"A"', '"B"').encode())
        with self.assertRaises(MappingError):
            m.by_id("B")

    def test_id_and_cell_number(self):
        m = NotebookMap(notebook("a").encode())
        self.assertEqual(m.by_id("B"), 2)
        for index in (0, -1, 3, True):
            with self.assertRaises(MappingError):
                m.region(index, Point(1, 1))

    def test_empty(self):
        for source in ("", ["", ""]):
            m = NotebookMap(notebook(source).encode())
            a, b = m.region(2, Point(1, 1))
            self.assertEqual(a, b)
        with self.assertRaisesRegex(MappingError, "no text coordinate"):
            NotebookMap(notebook([]).encode()).region(2, Point(1, 1))

    def test_bad_coordinates(self):
        m = NotebookMap(notebook("cat").encode())
        for p in (Point(0, 1), Point(2, 1), Point(1, 5), Point(1, 0)):
            with self.assertRaises(MappingError):
                m.region(2, p)
        with self.assertRaisesRegex(MappingError, "end precedes"):
            m.region(2, Point(1, 3), Point(1, 1))

    def test_surrogate_and_column_units(self):
        for ascii in (True, False):
            raw = notebook("🌅a", ascii=ascii)
            m = NotebookMap(raw.encode())
            for unit, a, b in [("utf16", 3, 4), ("codepoint", 2, 3)]:
                p, q = m.region(2, Point(1, a), Point(1, b), unit=unit)
                self.assertEqual(excerpt(raw, p, q), "a")
            with self.assertRaisesRegex(MappingError, "splits"):
                m.region(2, Point(1, 2), unit="utf16")
            a, b = m.region(2, Point(1, 1), Point(1, 2))
            self.assertEqual(json.loads('"' + excerpt(raw, a, b) + '"'), "🌅")

    def test_token_boundary_end_is_left_biased(self):
        raw = notebook(["first", "second"])
        m = NotebookMap(raw.encode())
        a, b = m.region(2, Point(1, 1), Point(1, 6))
        self.assertEqual(excerpt(raw, a, b), "first")
        a, b = m.region(2, Point(1, 6), Point(1, 12))
        self.assertEqual(excerpt(raw, a, b), "second")
        a, b = m.region(2, Point(1, 4), Point(1, 8))
        self.assertIn('",', excerpt(raw, a, b))

    def test_all_newline_forms(self):
        for separator in ("\r", "\r\n", "\n"):
            for source in ("x" + separator + "foo", ["x", separator, "foo"]):
                raw = notebook(source).replace("\n", "\r\n")
                a, b = NotebookMap(raw.encode()).region(2, Point(2, 1), Point(2, 4))
                self.assertEqual(excerpt(raw, a, b), "foo")

    def test_malformed_or_unsupported(self):
        for raw in (
            b"{}",
            b'{"cells":[],"cells":[],"nbformat":4}',
            b'{"cells":[{}],"nbformat":4}',
            b'{"cells":[{"source":[1]}],"nbformat":4}',
            b'{"nbformat":4,"cells":[],}',
            b'{"nbformat":true,"cells":[]}',
            b"{}\n{}",
        ):
            with self.assertRaises(ValueError):
                NotebookMap(raw)

    def test_invariant_across_tokenizations(self):
        rng = random.Random(216)
        for _ in range(70):
            text = "".join(rng.choice('ab\t"\\🌅é中\b') for _ in range(25))
            splits = sorted(rng.choices(range(len(text) + 1), k=8))
            chunks = [text[x:y] for x, y in zip([0] + splits, splits + [len(text)])]
            raw = notebook(
                chunks, ascii=rng.choice((True, False)), indent=rng.choice((0, None, 2))
            )
            m = NotebookMap(raw.encode())
            for i, char in enumerate(text):
                p, q = m.region(2, Point(1, i + 1), Point(1, i + 2))
                self.assertEqual(json.loads('"' + excerpt(raw, p, q) + '"'), char)
