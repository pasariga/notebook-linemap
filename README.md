# notebook-linemap

Translate **notebook cell coordinates** into the exact JSON lines and columns that a Git diff or CI report sees. Includes a Python API, an offline coordinate CLI, and a local Ruff-to-SARIF adapter. No notebook kernel, credentials, telemetry, or runtime dependencies.

For example, Ruff identifies an undefined name at **cell 2, row 1, column 17** in [the demo](examples/demo.ipynb). The highlighted text `oops` actually starts at **JSON line 21, column 42**: there is a Markdown cell, and the file stores an emoji and another Unicode character as JSON escapes. With Ruff 0.17.8, the native GitHub formatter gives this finding line 1, column 1; its native SARIF keeps cell-relative row 1. The adapter emits the physical `21:42–21:46` range.

## Quick start

Requires Python 3.10+; install from a checkout:

```sh
python -m pip install .
notebook-linemap locate examples/demo.ipynb --cell-id ex --row 1 --column 17 --end-row 1 --end-column 21
```

Use `--cell 2` instead of an ID for a one-based index counting **all** cells, including Markdown and raw cells (not execution count). Cell coordinates are one-based. End positions are exclusive. Input columns are Unicode code points or, with `--unit utf16`, UTF-16 code units; a column cutting a surrogate pair is rejected. The JSON result always uses code-point columns. Every location belongs to the exact bytes identified by the output SHA-256.

To map a **physical JSON line range back to source**, for example when
reviewing an inline diff on a notebook:

```sh
notebook-linemap raw-lines examples/demo.ipynb --start-line 21 --end-line 21
# Optionally require the exact revision with --sha256 <digest>.
```

The result contains every intersecting cell and its half-open
`startOffset`/`endOffset` in decoded Unicode code points. Lines are 1-based
and the end line is inclusive. Raw lines follow Git's LF/CRLF convention;
a final newline does not add a virtual line. An empty list means no source characters were
on those lines; a minified line can intersect several cells. A raw line may
contain only part of a source token or several logical lines. Metadata,
outputs, quotes and JSON separators do not count as source. The digest identifies
the bytes actually read; `--sha256` rejects a mismatched revision rather than
guessing where an old review comment belongs. This does not resolve historical
GitHub comment anchors or infer an exact column from a line-only comment.

The Python API is `NotebookMap(raw).source_at_raw_lines(start_line, end_line)`;
each `SourceRange` has `cell`, `start` and `end` fields. Offsets can be used
to slice `mapping.cells[r.cell - 1].source[r.start:r.end]`.

To lint explicit files and produce a portable SARIF 2.1.0 report, install [Ruff](https://docs.astral.sh/ruff/) separately:

```sh
python -m pip install ruff
notebook-linemap ruff --select F821 examples/demo.ipynb > findings.sarif
# Optional lint gate (0 = no findings; 1 = findings; 2 = tool/input failure):
notebook-linemap ruff --fail-on-findings examples/demo.ipynb > findings.sarif
```

The adapter takes Python notebooks rather than a stale lint report. It reads each file once, sends **those bytes** to Ruff on stdin, maps its diagnostics, then rechecks file contents before emitting the report. Reports identify the input bytes for downstream consumers; later checkout changes still require regenerating them. Relative URIs use the current directory or `--root` (paths passed on the command line are relative to the *working directory*). By default findings do not make report generation fail. A diagnostic lacking usable coordinates is retained at file level with a reason, not assigned a plausible line number. An error generating the report yields no report on stdout.

Ruff's settings, rules, inline suppressions, and treatment of magics still apply. The adapter disables fixing, forces the explicitly named files through the exclusion filter and uses notebook parsing even if Ruff has a different extension mapping. When kernel/language metadata is present it must identify lowercase `python` unambiguously. Ruff can silently skip files labelled `Python`, `ipython`, or with an unlabeled kernelspec, so this adapter rejects them instead. With neither metadata record present, Ruff uses its default. The separate coordinate mapper is language-agnostic. No findings means only that Ruff reported none. The tool never executes cells, applies lint fixes, uploads SARIF, or posts PR comments.

## API

```python
from pathlib import Path
from notebook_linemap import NotebookMap, Point

m = NotebookMap(Path("examples/demo.ipynb").read_bytes())
a, b = m.region(m.by_id("ex"), Point(1, 17), Point(1, 21))
assert (a.line, a.column, b.line, b.column) == (21, 42, 21, 46)
```

The mapper needs the actual UTF-8 nbformat 4 JSON, not a parsed notebook that has lost spacing and escape spelling. It supports a source string or array of strings, including arbitrary chunk boundaries, literal or escaped Unicode, and LF/CRLF/CR. It locates the selected cell's `source` structurally; identical text in output, metadata or another cell is not a match. It is not a full validator of all nbformat fields.

* A single JSON string can represent many logical source lines on **one physical file line**. Column precision matters; a line-only review UI may highlight the entire JSON line.
* A range crossing separate source strings is a covering JSON range, so it can include quotes, commas and padding between those strings. Its physical range is for display, not patching the raw JSON.
* Cell numbers can change when cells move. Use the unique cell ID when available. Duplicate IDs are refused for ID lookup. Invalid coordinates are not rounded or clamped.
* A converter like [json-source-map](https://pypi.org/project/json-source-map/) locates JSON **values**. This mapper locates characters *inside* the decoded strings, and handles fragmented lines and escape widths. [nbdime](https://nbdime.readthedocs.io/) compares whole notebooks; this tool does not diff or execute them.
* The limitation is not confined to one linter: [typedframes documents](https://typedframes.readthedocs.io/en/latest/api/cli/) that its GitHub annotations use cell-relative coordinates. This project provides a general mapping API; only Ruff has a bundled adapter today.

## Development and validation

```sh
python -m unittest discover -s tests
# Set RUFF_BIN=/absolute/path/to/ruff for the real CLI integration if it is not on PATH.
```

In addition to Unicode, repeated text and stale-file checks, the suite verifies character ranges across randomized JSON token boundaries. Read [verification notes](VERIFICATION.md) for the public fixtures and tested boundaries.

## 0.1.1 changes

Ruff now treats every accepted spelling of `.ipynb` (for example, `.IPYNB` and `.IpYnB`) as a notebook rather than Python source. The original filename, including its case, is preserved for path-based lint policy and report links. Lowercase notebook behavior is unchanged.
