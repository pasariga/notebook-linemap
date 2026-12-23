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

To lint explicit files and produce a portable SARIF 2.1.0 report, install [Ruff](https://docs.astral.sh/ruff/) separately:

```sh
python -m pip install ruff
notebook-linemap ruff --select F821 examples/demo.ipynb > findings.sarif
# Optional lint gate (0 = no findings; 1 = findings; 2 = tool/input failure):
notebook-linemap ruff --fail-on-findings examples/demo.ipynb > findings.sarif
```

The adapter takes Python notebooks rather than a stale lint report. It reads each file once, sends **those bytes** to Ruff on stdin, maps its diagnostics, then rechecks file contents before emitting the report. Reports identify the input bytes for downstream consumers; later checkout changes still require regenerating them. Relative URIs use the current directory or `--root` (paths passed on the command line are relative to the *working directory*). By default findings do not make report generation fail. A diagnostic lacking usable coordinates is retained at file level with a reason, not assigned a plausible line number. An error generating the report yields no report on stdout.

Ruff's settings, rules, inline suppressions, and treatment of magics still apply. The adapter disables fixing, forces the explicitly named files through the exclusion filter and uses notebook parsing even if Ruff has a different extension mapping. When kernel/language metadata is present it must identify lowercase `python` unambiguously. Ruff can silently skip files labelled `Python`, `ipython`, or with an unlabeled kernelspec, so this adapter rejects them instead. With neither metadata record present, Ruff uses its default. The separate coordinate mapper is language-agnostic. No findings means only that Ruff reported none. The tool never executes cells, applies lint fixes, uploads SARIF, or posts PR comments.

## Review a Git pull request (preview)

**[Copy the complete read-only GitHub Actions workflow](docs/pr-workflow.md)**, or run:

```sh
notebook-linemap git-delta --base main --head HEAD --isolated --select F821 --fail-on-findings > review.sarif
```

No manually exported baseline or checked-out base branch is needed. The Git mode resolves both refs once, reads **committed objects** only and works in bare repositories. It compares by path or a unique identical notebook blob that moved. A rewritten or ambiguous move is reported as an unpaired addition/removal; findings on the added path stay for review. Submodules are out of scope. The report includes commit and blob IDs, pairing decisions, counts, and the paths not linted because inputs and policy were identical. `--include-matched` also lints identical pairs and includes their observations.

Choose your policy explicitly:

* **`--isolated`**: ignore project settings. Apply the same explicit rules to both snapshots. Changes to other files (including existing project settings) do not alter this isolated result.
* **`--policy-file ruff.toml`**: use the committed HEAD version of this root config for both inputs, with each file's own original path. The report flags whether the policy itself changed. This counterfactual compares notebook content/paths under today's policy; it is **not** a historical policy comparison.
* Add **`--policy-revisions each`** to replay each side under its own version of that named config. A config-only change can then reveal findings in an unchanged notebook. It does not establish whether a change was caused by code, config, or both.

The Git preview intentionally models only **F821**, **T201**, and **E501** (select explicit rule codes). The explicit selectors are sent as Ruff's `--select`, not inferred from the config. Config options supported here are `builtins`, `target-version`, `line-length`, and `lint` selection/ignore options including portable repo-relative per-file ignores; Ruff performs the actual interpretation. `extend`, external paths and other unsupported config keys are refused. It reads only the named root policy, not nested policy files or other source files; changed nonselected policy paths are listed. For full-checkout analyses or other rules, use your project’s normal Ruff check. Git 2.45+ and POSIX are required for Git mode; committed TOML policies additionally require Python 3.11+.

## Compare two notebook revisions (preview)

A Git diff can mark every JSON line changed just because notebook indentation changed; conversely, removing a definition in one code cell can introduce a new undefined-name finding in a different cell whose lines **did not change**. For incremental review, compare the lint observations themselves:

```sh
git show HEAD~1:examples/demo.ipynb > /tmp/before.ipynb
notebook-linemap ruff-delta --base /tmp/before.ipynb examples/demo.ipynb --select F821 > delta.sarif
```

Supply both files explicitly. Each entire notebook is passed to the **same installed Ruff, rules and current target filename**. Thus a per-file ignore matching the temporary baseline filename is not applied. This tests the two snapshots under today's project settings; it does not reconstruct historical project configurations, or freeze settings or executables edited concurrently. Run on a stable checkout. Content changes to either input during the comparison are detected.

The report omits only one-to-one matches with identical rule, severity, message and cell-relative span. Normally the same unique cell ID and unchanged decoded source anchor the match. For older notebooks without IDs, a code cell can instead match by its original position **only** if its source occurs once in the entire notebook and both files have exactly the same ordered sequence of cell types, IDs and decoded sources. Clearing outputs or changing JSON indentation alone can qualify; any source edit, insertion, deletion, or reordering that changes this sequence disables the fallback. Repeated source and duplicate IDs cannot anchor an ID-less match. When the same rule and message might refer to a different occurrence and the mapping is ambiguous, the finding stays in the report with `comparison: needs_review`. `new_observation` means the identical observation was absent in the baseline for an otherwise unchanged cell, or the rule, severity and message were absent from that baseline entirely. Neither is a claim about when an underlying defect arose. A malformed or incomplete baseline with a file-level or syntax diagnostic is refused. There is no patching, suppression in the notebook, or guesswork based on equal rule counts.

The run's `properties.notebookComparison` records both input digests and counts. Add `--include-matched` for a full audit; `--fail-on-findings` returns 1 for new **or uncertain** current observations, never for matched ones. This is not a general SARIF diff: it performs fresh whole-notebook Ruff evaluations and uses Jupyter cell identity. Pass its results to a whole-file/no-filter review mode to keep cross-cell regressions outside added Git lines visible. For ordinary navigation without baseline comparisons, continue to use `ruff`.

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

## 0.2.0a3 changes

The comparison can recognize unchanged lint findings in legacy notebooks when only outputs or serialization change. See the [real notebook and nbstripout replay](VERIFICATION.md#legacy-notebooks-without-cell-ids).

## 0.2.0a2 changes

Ruff now treats every accepted spelling of `.ipynb` (for example, `.IPYNB` and `.IpYnB`) as a notebook rather than Python source. The original filename, including its case, is preserved for path-based lint policy and report links. Lowercase notebook behavior is unchanged.
