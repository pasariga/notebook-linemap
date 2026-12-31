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

## Reverse raw-line mapping

The following public review examples were checked against the indicated PR
head snapshots, not the comments' original historical commits. The raw files
are not bundled. Hashes identify the bytes used:

| Snapshot | SHA-256 | Inclusive raw lines | Result (cell, decoded offsets) |
| --- | --- | --- | --- |
| [TensorFlow docs #1218](https://github.com/tensorflow/docs/pull/1218#discussion_r350422667), `d3d394c201fcdc49e62dce40e341b57d96d71c48` | `3ed3ad685599349356357df782a3210437ac2170d86e867421b9ce53adb4d871` | 118 | 6, [127,166) |
| [OpenAI cookbook #2812](https://github.com/openai/openai-cookbook/pull/2812#discussion_r3763047778), `601ec29f5c7032fb91e517c3f2a4ca9a3232080f` | `2f9a6a2c62d47083328557e8a0a39319882ffa329d01083bbd480061583ed1e8` | 1376–1383 | 20, [658,1207) |
| [OpenAI cookbook #2923](https://github.com/openai/openai-cookbook/pull/2923#discussion_r3799260353), `d9b47dc3d14cb9bff60f4e360c60790dda42bc13` | `d71a8835f10bf0dc2a97d234948f38977639fce47e8aeb3302a9dd26027db882` | 1 | no source |

Cell sets for 123 current-head comments across these notebooks agreed with
an independent `json-source-map` 0.6.1 comparison: 115 unique source cells,
8 with no source. This does not establish historical comment anchor validity
or infer columns from line-only comments.

An independent JSON-token oracle also checked 44,332 line ranges in 400
randomized notebooks and 1,078 line queries in three Microsoft ML-For-Beginners
snapshots (PR #1136). Raw line numbers are revision-specific; an outdated
review anchor must not be interpreted against a different revision.
