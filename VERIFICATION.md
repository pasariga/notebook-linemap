# Verification

Tested locally on Linux and Python 3.12, against Ruff **0.14.13** and **0.17.8**. The local tests run through the actual CLI; no notebook cells are executed. These checks do not demonstrate adoption, cross-platform behaviour or rendering in GitHub's hosted code-scanning UI.

| Input | Finding (cell:row:column) | Physical JSON region, exclusive end |
| --- | --- | --- |
| Included demo, both Ruff versions | `oops` (2:1:17) | 21:42–21:46 |
| Included demo, both Ruff versions | `missing` (2:2:5) | 22:14–22:21 |
| [nbformat's actual v4.5 notebook](https://github.com/jupyter/nbformat/blob/cfb73afdd2a7f358953f2a34f747fd0d0e9d6288/tests/test4.5.ipynb) | `print` (4:3:1) | 44:6–44:11 |
| [typedframes example](https://github.com/w-martin/typedframes/blob/df5d5134d269e00d83c25f6cddafec3ace2d0857/examples/features/ipynb_example.ipynb) | `print` (2:21:1; 4:4:1) | 61:6–61:11; 89:6–89:11 |
| Same typedframes example | E501 (10:1:89) | 152:98–152:107 |

The external notebooks were unchanged and are linked, not bundled. Use the raw files at those commits and run `notebook-linemap ruff --select T201,E501 --root . first.ipynb second.ipynb`. The SARIF result for the two notebooks was validated against the public SARIF 2.1.0 JSON schema. The checked regions were independently read back from the unparsed file text.

The committed tests also cover fragmented and single-string sources, end-exclusive token boundaries, physical CRLF, logical CR/CRLF/LF, metadata/output decoys, cell-ID ambiguity, literal and escaped astral characters, invalid UTF-16 positions, and 1,750 individual character mappings from deterministic randomized strings. An injected file change is refused with exit code 2 and no output; the real Ruff integration exercises a configuration with exclusions and fix-only mode. Where supported, it also reverses a configuration that would otherwise parse notebooks as plain Python.

## Notebook-aware comparison preview

Three controlled local Git repositories retained an existing F821 in one cell and varied reindentation and a removed definition in another. Reviewdog 0.21.3's physical added-line filter reported the old error on reindentation, missed the newly undefined variable on a different unchanged cell, and reported both old and new when the operations were combined. Fresh before/after linting with stable cell identity retained 0, 1 and 1 findings, respectively. This illustrates different semantics, not a reviewdog defect.

In an equal-count swap of the same undefined name between two differently identified cells, Microsoft sarif-tools 3.0.5 `sarif diff` reported +0/-0 by design: its documented metric is issue-type counts. The notebook comparison returned the new location for review rather than suppressing it.

The [actual notebook fix in spot-the-glitch #35](https://github.com/denizin42/spot-the-glitch/pull/35) removed two F821 findings in each of two notebook paths. This is one project, with shared content across the two files, not two independent adopters. Running the old versions as a reverse regression control retained both errors in each (raw lines 831 and 856). In the normal forward direction, the main notebook's F821/T201/E501 results went 47 to 46; 34 head occurrences were matched and 12 stayed for review. This is conservative: editing one line in a cell can cause other findings in that cell to need review. No claims of user adoption or value for every notebook.

Two notebook pairs in [TorchGeo #1124](https://github.com/torchgeo/torchgeo/pull/1124) had old `language_info.name = "ipython"`. Both tested Ruff versions silently skipped such inputs, including a minimal sentinel with a known F821; these comparisons were declined instead of misrepresenting that as zero historical issues. No notebook code ran, and no datasets were fetched.

## Repository and consumer acceptance

[xulabs/edu #59](https://github.com/xulabs/edu/pull/59) fixed a single omitted OpenCV import at the top of a real image-homography tutorial. The original had 47 occurrences of the same F821 in 10 cells; the fixed notebook had none. The backward comparison is an explicit regression control, **not** a claim that the upstream reintroduced this bug. The fixed-to-original Git change removed one JSON line and added none. Reviewdog 0.21.3's default added-line filter emitted zero findings; the notebook delta consumed with `nofilter` retained 47. Each reported physical range independently selected the literal `cv2`. nbdime 4.0.4 correctly identified the deleted import as a single source change; that structural diff does not itself compute the 47 downstream lint observations.

The Git comparison also ran on the two original public commit trees, via a bare repository without a working copy. Across the **290 tracked notebooks**, 289 had identical path, blob and policy; only the changed notebook needed the two Ruff executions. Both forward and reverse comparisons used local objects only. Additional automated integration checks cover a dirty working tree, disabled external diff/textconv/clean/smudge markers, absent Git blobs, nested path-glob effects on exact-content renames, ambiguous moves, and a policy-only change affecting a notebook whose blob stayed unchanged. These are developer-run checks, not evidence of external users or of how annotations render in the hosted GitHub UI.

## Legacy notebooks without cell IDs

[Claude Cookbooks PR #253](https://github.com/anthropics/claude-cookbooks/pull/253) introduced a lint gate and cleaned up existing notebooks. We used its pinned Ruff 0.14.2 and merged pyproject.toml on **both** snapshots. Seven selected nbformat 4.0–4.4 notebooks from the parent commit `4f3b4787e758be7f42f41381c9a25e4bf644c034` had no cell IDs. Under this policy the parent yielded eight findings on four files (F401, F541, F841, E401, E722), and the merged revision `35bced565449cc1b00c0bf7339794e63f3722953` yielded zero. The ordinary Ruff check found the same eight: the advantage is not additional detections. Its GitHub formatter printed 1:1 for all eight; the stable mapper's eight physical ranges were independently decoded back to the expected source text.

We also applied nbstripout 0.9.2 separately to the seven historical parent notebooks, clearing 45 outputs. Comparing these output-stripped files to their originals with 0.2.0a2 retained all eight findings as uncertain. With the legacy slot matcher, all seven comparisons pass without re-reporting the eight unchanged observations. The reversed real cleanup (a regression **control**, not an upstream event) still reports all eight. Project-wide CI, notebook execution, hosted GitHub rendering and third-party adoption were not tested.

To reproduce one file from a checkout containing both commits, using the two revisions above as BASE and HEAD, in a separate scratch directory:

```sh
# REPO is an absolute path to the cookbook Git checkout.
p=capabilities/classification/guide.ipynb
mkdir -p "$(dirname "$p")"
git -C "$REPO" show "$HEAD:pyproject.toml" > pyproject.toml
git -C "$REPO" show "$BASE:$p" > before.ipynb
cp before.ipynb "$p"
nbstripout "$p"
notebook-linemap ruff-delta --base before.ipynb --fail-on-findings "$p" > review.sarif
```

Use the actual project policy via `ruff-delta` for this example; the Git preview's three explicit selectors do not include the five historical rules. The other files were `capabilities/summarization/guide.ipynb`, `multimodal/getting_started_with_vision.ipynb`, `multimodal/reading_charts_graphs_powerpoints.ipynb`, `misc/using_citations.ipynb`, `tool_evaluation/tool_evaluation.ipynb`, and `third_party/Wikipedia/wikipedia-search-cookbook.ipynb`.
