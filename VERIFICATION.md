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
