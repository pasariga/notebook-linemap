"""Map decoded notebook source positions to positions in its exact JSON serialization."""

from __future__ import annotations

import json
import re
from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from functools import cached_property


class MappingError(ValueError):
    """No unambiguous physical coordinate is available."""


def _invalid(value):
    raise MappingError(f"invalid JSON constant: {value}")


_DEC = json.JSONDecoder(parse_constant=_invalid)
_WS = re.compile(r"[ \t\r\n]*")
_NL = re.compile(r"\r\n|\r|\n")


@dataclass(frozen=True)
class Point:
    """A one-based line and Unicode-code-point column."""

    line: int
    column: int


@dataclass(frozen=True)
class SourceRange:
    """A cell's half-open decoded Unicode-code-point offsets."""

    cell: int
    start: int
    end: int


class _Cursor:
    """Parse the containers that own cell source tokens; skip irrelevant JSON values."""

    def __init__(self, text):
        self.text = text
        self.i = 0

    def pos(self):
        self.i = _WS.match(self.text, self.i).end()
        return self.i

    def take(self, token):
        if self.text.startswith(token, self.pos()):
            self.i += len(token)
            return True
        return False

    def need(self, token):
        if not self.take(token):
            raise MappingError(f"expected {token!r} at character {self.i}")

    def value(self):
        v, self.i = _DEC.raw_decode(self.text, self.pos())
        return v

    def array(self, parse):
        self.need("[")
        items = []
        if self.take("]"):
            return items
        while True:
            items.append(parse())
            if self.take("]"):
                return items
            self.need(",")

    def object(self, field):
        self.need("{")
        keys = set()
        if self.take("}"):
            return
        while True:
            if not self.text.startswith('"', self.pos()):
                raise MappingError("expected JSON object key")
            key = self.value()
            if key in keys:
                raise MappingError(f"ambiguous duplicate key {key!r}")
            keys.add(key)
            self.need(":")
            field(key)
            if self.take("}"):
                return
            self.need(",")


class Cell:
    def __init__(self, tokens, cell_id, raw):
        self.tokens = tokens
        self.id = cell_id
        self._raw = raw

    @cached_property
    def source(self):
        return "".join(s for _, s in self.tokens)

    @cached_property
    def _starts(self):
        return [0] + [m.end() for m in _NL.finditer(self.source)]

    @cached_property
    def _ends(self):
        return [m.start() for m in _NL.finditer(self.source)] + [len(self.source)]

    @cached_property
    def _spans(self):
        starts, ends = [], []
        for begin, value in self.tokens:
            pos = begin + 1  # after the JSON opening quote
            for ch in value:
                if 0xD800 <= ord(ch) <= 0xDFFF:
                    raise MappingError("unpaired Unicode surrogate in cell source")
                starts.append(pos)
                if self._raw[pos] != "\\":
                    pos += 1
                elif self._raw[pos + 1] != "u":
                    pos += 2
                else:
                    pos += 12 if ord(ch) > 0xFFFF else 6
                ends.append(pos)
            if self._raw[pos] != '"':
                raise MappingError("could not index cell source token")
        return starts, ends

    def offset(self, row, col, unit):
        if type(row) is not int or not 1 <= row <= len(self._starts):
            raise MappingError(f"cell row out of bounds: {row}")
        if type(col) is not int or col < 1:
            raise MappingError(f"invalid cell column: {col}")
        a, b = self._starts[row - 1], self._ends[row - 1]
        if unit == "codepoint":
            if a + col - 1 <= b:
                return a + col - 1
        elif unit == "utf16":
            remaining = col - 1
            for index in range(a, b):
                if remaining == 0:
                    return index
                remaining -= 2 if ord(self.source[index]) > 0xFFFF else 1
                if remaining < 0:
                    raise MappingError("column splits a UTF-16 surrogate pair")
            if remaining == 0:
                return b
        else:
            raise MappingError(f"unknown column unit: {unit}")
        raise MappingError(f"cell column out of bounds: {col}")

    def physical(self, offset, *, end=False):
        starts, ends = self._spans
        if not starts:
            if self.tokens:
                return self.tokens[0][0] + 1
            # There is no JSON source string to point into for an empty array.
            raise MappingError("empty source array has no text coordinate")
        if end and offset:
            return ends[offset - 1]
        return starts[offset] if offset < len(starts) else ends[-1]


class NotebookMap:
    """Immutable source map for UTF-8 nbformat 4 JSON. Never executes notebook code."""

    def __init__(self, raw: bytes):
        self.text = raw.decode("utf-8")
        self._lines = [0] + [m.end() for m in _NL.finditer(self.text)]
        c = _Cursor(self.text)
        cells = None
        version = None
        self.languages = []
        self.has_language_metadata = False

        def token():
            start = c.pos()
            value = c.value()
            if not isinstance(value, str):
                raise MappingError("expected a source string")
            return start, value

        def cell():
            source = None
            ident = None

            def field(key):
                nonlocal source, ident
                if key == "source":
                    anchor = c.pos()
                    source = (
                        c.array(token)
                        if self.text.startswith("[", anchor)
                        else [token()]
                    )
                elif key == "id":
                    ident = c.value()
                    if not isinstance(ident, str):
                        raise MappingError("cell ID must be a string")
                else:
                    c.value()

            c.object(field)
            if source is None:
                raise MappingError("cell has no source")
            return Cell(source, ident, self.text)

        def root(key):
            nonlocal cells, version
            if key == "cells":
                cells = c.array(cell)
            elif key == "metadata":
                meta = c.value()
                if isinstance(meta, dict):
                    for section, keyname in (
                        ("language_info", "name"),
                        ("kernelspec", "language"),
                    ):
                        self.has_language_metadata |= section in meta
                        item = meta.get(section)
                        if isinstance(item, dict) and isinstance(
                            item.get(keyname), str
                        ):
                            self.languages.append(item[keyname])
            elif key == "nbformat":
                version = c.value()
            else:
                c.value()

        c.object(root)
        if c.pos() != len(self.text):
            raise MappingError("trailing data")
        if type(version) is not int or version != 4 or cells is None:
            raise MappingError("expected an nbformat 4 notebook with cells")
        self.cells = cells

    @cached_property
    def _raw_line_starts(self):
        # Git counts LF-delimited lines; a final LF does not create another line.
        return [0] + [
            m.end() for m in re.finditer("\n", self.text) if m.end() < len(self.text)
        ]

    def source_at_raw_lines(
        self, start_line: int, end_line: int | None = None
    ) -> list[SourceRange]:
        """Return source intersections with inclusive physical JSON lines.

        A line may contain multiple cells or no source. Offsets refer to decoded
        cell text, not raw JSON; delimiters and metadata are never included.
        """
        end_line = start_line if end_line is None else end_line
        if (
            type(start_line) is not int
            or type(end_line) is not int
            or not 1 <= start_line <= end_line <= len(self._raw_line_starts)
        ):
            raise MappingError("raw line range out of bounds")
        lo = self._raw_line_starts[start_line - 1]
        hi = (
            self._raw_line_starts[end_line]
            if end_line < len(self._raw_line_starts)
            else len(self.text)
        )
        ranges = []
        for index, cell in enumerate(self.cells, 1):
            starts, ends = cell._spans
            a, b = bisect_right(ends, lo), bisect_left(starts, hi)
            if a < b:
                ranges.append(SourceRange(index, a, b))
        return ranges

    def by_id(self, cell_id):
        """Return the one-based cell index for a unique ID."""
        found = [i for i, c in enumerate(self.cells, 1) if c.id == cell_id]
        if len(found) != 1:
            raise MappingError(
                f"expected exactly one cell with ID {cell_id!r}, found {len(found)}"
            )
        return found[0]

    def _point(self, offset):
        line = bisect_right(self._lines, offset)
        return Point(line, offset - self._lines[line - 1] + 1)

    def region(
        self, cell: int, start: Point, end: Point | None = None, *, unit="codepoint"
    ):
        """Return [start,end) in raw JSON code-point columns; all cell indices count from one."""
        if type(cell) is not int or not 1 <= cell <= len(self.cells):
            raise MappingError(f"cell index out of bounds: {cell}")
        c = self.cells[cell - 1]
        a = c.offset(start.line, start.column, unit)
        end = end or start
        b = c.offset(end.line, end.column, unit)
        if a > b:
            raise MappingError("end precedes start")
        p = self._point(c.physical(a))
        return p, self._point(c.physical(b, end=True)) if b > a else p
