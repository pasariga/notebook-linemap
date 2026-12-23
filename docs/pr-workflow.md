# Review new notebook lint findings in a pull request

For the **v0.2.0a2 preview**. In a repository containing Python notebooks, add this file as `.github/workflows/notebook-review.yml`. It compares the PR's exact base and head commits with a fixed F821 (undefined name) policy. One removed definition can affect a cell on a line the PR didn't edit, so the gate uses all comparable findings, not an added-line filter.

```yaml
name: Notebook lint delta
on: pull_request
permissions:
  contents: read

jobs:
  changed-notebooks:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@11bd71901bbe5b1630ceea73d27597364c9af683 # v4.2.2
        with:
          ref: ${{ github.event.pull_request.head.sha }}
          fetch-depth: 0
          persist-credentials: false
      - uses: actions/setup-python@a26af69be951a213d495a4c3e4e4022e16d87065 # v5.6.0
        with:
          python-version: '3.12'
      - name: Compare committed notebook snapshots
        env:
          BASE_SHA: ${{ github.event.pull_request.base.sha }}
          HEAD_SHA: ${{ github.event.pull_request.head.sha }}
        shell: bash
        run: |
          cd "$RUNNER_TEMP"
          python -m venv notebook-review-env
          py="$RUNNER_TEMP/notebook-review-env/bin/python"
          "$py" -I -m pip --isolated install \
            "https://github.com/pasariga/notebook-linemap/releases/download/v0.2.0a2/notebook_linemap-0.2.0a2-py3-none-any.whl" \
            "ruff==0.17.8"
          set +e
          "$py" -I -m notebook_linemap git-delta \
            --repo "$GITHUB_WORKSPACE" --base "$BASE_SHA" --head "$HEAD_SHA" \
            --isolated --select F821 --fail-on-findings \
            --executable "$RUNNER_TEMP/notebook-review-env/bin/ruff" > notebook-review.sarif
          result=$?
          set -e
          if [ "$result" -le 1 ]; then
            jq -c '.runs[0].properties.gitComparison | {baseCommit, headCommit, lintRuns, dispositions}' notebook-review.sarif
            jq -c '.runs[0].results[] | {ruleId, message, location:.locations[0].physicalLocation}' notebook-review.sarif
          fi
          exit "$result"
```

This compares **two complete endpoint trees**, not the edits attributable to the PR author. If the base branch has moved since the fork, those differences are included. To compare from the fork point instead, resolve `git merge-base "$BASE_SHA" "$HEAD_SHA"` and pass that verified commit as `--base`.

**Exit codes:** 0 means no new or uncertain observation under this explicit comparison, not “the repository has no lint errors”; 1 means findings require review; 2 means inputs or policies could not be compared. Watch for missing commits in shallow repositories. No notebook cells or PR-provided scripts are run. The job doesn't upload the SARIF, post comments, or use `pull_request_target`.

To replicate locally, use Git 2.45 or later on a POSIX system, Python 3.10+, and Ruff. From anywhere, with both commit objects available locally:

```sh
notebook-linemap git-delta --repo /path/to/project \
  --base HEAD~1 --head HEAD --isolated --select F821 --fail-on-findings > notebook-review.sarif
```

The repo can be **bare**. Files are addressed by their exact Git object identities, not checkout content or timestamps. Git-LFS pointers, missing required objects, symlink notebooks, and unsupported inputs produce explicit errors rather than an empty report. Submodules are listed but not traversed. The program never fetches missing objects or invokes Git's diff, textconv, or checkout filters.
