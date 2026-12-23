"""Notebook lint comparison over immutable local Git objects and explicit policy."""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import tempfile
from collections import Counter
from pathlib import Path, PurePosixPath
from types import SimpleNamespace
from urllib.parse import quote

from .baseline import compare
from .core import MappingError, NotebookMap

SUPPORTED = {"F821", "T201", "E501"}
MODES = {b"100644", b"100755"}


def git(repo, *args):
    # Neither a dirty index nor checkout content participates. Missing promisor objects
    # must not cause a network fetch. Require a Git that supports the global flag.
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(
        GIT_CONFIG_NOSYSTEM="1",
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_TERMINAL_PROMPT="0",
        GIT_OPTIONAL_LOCKS="0",
    )
    cp = subprocess.run(
        ["git", "--no-lazy-fetch", "--no-replace-objects", "-C", repo, *args],
        capture_output=True,
        check=False,
        env=env,
    )
    if cp.returncode:
        raise MappingError("git: " + cp.stderr.decode("utf-8", "replace").strip())
    return cp.stdout


def resolve(repo, ref):
    rev = (
        git(repo, "rev-parse", "--verify", "--end-of-options", ref + "^{commit}")
        .decode()
        .strip()
    )
    if not re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", rev):
        raise MappingError(f"ref did not resolve to a commit: {ref!r}")
    return rev


def tree(repo, commit):
    nb, policies, submodules = {}, {}, []
    for rec in git(repo, "ls-tree", "-rz", "--full-tree", commit).split(b"\0"):
        if not rec:
            continue
        header, raw = rec.split(b"\t", 1)
        mode, kind, sha = header.split()
        path = os.fsdecode(raw)
        pname = PurePosixPath(path)
        if kind == b"commit":
            submodules.append(path)
            continue
        if pname.suffix.lower() == ".ipynb":
            store = nb
        elif pname.name in ("ruff.toml", ".ruff.toml", "pyproject.toml"):
            store = policies
        else:
            continue
        if mode not in MODES:
            if store is nb:
                raise MappingError(f"not a regular notebook blob: {path!r}")
            store[path] = "unsupported-mode:" + mode.decode() + ":" + sha.decode()
            continue
        if (
            pname.is_absolute()
            or ".." in pname.parts
            or not raw.isascii()
            and raw.decode("utf-8", "replace").encode() != raw
        ):
            raise MappingError(
                "unsupported Git path; notebook paths must be relative UTF-8"
            )
        store[path] = sha.decode()
    return nb, policies, submodules


def pairs(old, new):
    """Same paths, then unique matching contents only; no heuristic identity guesses."""
    both = old.keys() & new.keys()
    out = [(p, p, "same_path") for p in both]
    removed = set(old) - both
    added = set(new) - both
    old_count, new_count = Counter(old.values()), Counter(new.values())
    old_unique = {
        old[p]: p for p in removed if old_count[old[p]] == new_count[old[p]] == 1
    }
    for p in sorted(added.copy()):
        if new[p] in old_unique:
            src = old_unique[new[p]]
            out.append((src, p, "unique_identical_blob_move"))
            removed.remove(src)
            added.remove(p)
    return sorted(
        out
        + [(p, None, "removed") for p in removed]
        + [(None, p, "unpaired_addition") for p in added],
        key=lambda p: p[1] or p[0],
    )


def policy(root, name, raw):
    """Use Ruff's real parser after rejecting non-portable/file-dependent options."""
    try:
        import tomllib
    except ImportError as exc:
        raise MappingError(
            "reading committed TOML policy requires Python 3.11+"
        ) from exc
    settings = tomllib.loads(raw.decode("utf-8"))
    if name == "pyproject.toml":
        tool = settings.get("tool")
        settings = tool.get("ruff") if isinstance(tool, dict) else None
        if not isinstance(settings, dict):
            raise MappingError("pyproject.toml has no [tool.ruff] policy")
    supported = {"builtins", "target-version", "line-length", "lint"}
    extras = set(settings) - supported
    if extras:
        raise MappingError(f"unsupported committed policy keys: {sorted(extras)}")
    lint = settings.get("lint", {})
    if not isinstance(lint, dict) or set(lint) - {
        "select",
        "extend-select",
        "ignore",
        "extend-ignore",
        "per-file-ignores",
        "extend-per-file-ignores",
    }:
        raise MappingError(
            "committed lint policy contains an unsupported option (no filesystem-dependent rules)"
        )
    for key in ("per-file-ignores", "extend-per-file-ignores"):
        pats = lint.get(key, {})
        if not isinstance(pats, dict) or any(
            not isinstance(pat, str)
            or pat.startswith(("/", "~"))
            or ".." in PurePosixPath(pat).parts
            or "\\" in pat
            or ":" in pat
            or "$" in pat
            for pat in pats
        ):
            raise MappingError(
                "per-file ignores must be portable repository-relative patterns"
            )
    (root / name).write_bytes(raw)
    return ["--config", str(root / name)]


def run(args):
    from .cli import _lint, report_finding

    if os.name == "nt":
        # Git names can contain backslash on POSIX but are separators on Windows.
        # Fail rather than let an unexpected path escape the private policy root.
        raise MappingError(
            "git-delta has not yet established Windows Git path semantics"
        )
    repo = args.repo.resolve(strict=True)
    if not 1 <= args.max_blob_mib <= 2048:
        raise MappingError("--max-blob-mib must be 1..2048")
    selectors = set(args.select.split(","))
    if not selectors or not selectors <= SUPPORTED:
        raise MappingError(
            "git-delta supports only the explicitly scoped rules F821,T201,E501"
        )
    if args.isolated and args.policy_revisions == "each":
        raise MappingError("--policy-revisions each needs --policy-file")
    a, b = (resolve(repo, x) for x in (args.base, args.head))
    old, po, so = tree(repo, a)
    new, pn, sn = tree(repo, b)

    def blob(sha):
        size = int(git(repo, "cat-file", "-s", sha))
        if size > args.max_blob_mib * 1024 * 1024:
            raise MappingError(
                f"blob {sha} exceeds --max-blob-mib; no comparison produced"
            )
        data = git(repo, "cat-file", "blob", sha)
        if len(data) != size:
            raise MappingError("incomplete local Git object")
        if data.startswith(b"version https://git-lfs.github.com/spec/v1\n"):
            raise MappingError(
                f"Git LFS pointer {sha} is not a notebook; no download performed"
            )
        return data

    other_policies = sorted(
        p for p in set(po) | set(pn) if p != args.policy_file and po.get(p) != pn.get(p)
    )
    mode = "isolated" if args.isolated else args.policy_revisions
    selected = None if args.isolated else args.policy_file
    base_policy = head_policy = None
    if selected:
        if selected not in {"ruff.toml", ".ruff.toml", "pyproject.toml"}:
            raise MappingError(
                "policy-file must name a supported root-level Ruff TOML file"
            )
        head_policy = pn.get(selected)
        base_policy = po.get(selected) if mode == "each" else head_policy
        if (
            not head_policy
            or not base_policy
            or any(
                p.startswith("unsupported-mode:") for p in (head_policy, base_policy)
            )
        ):
            raise MappingError(
                "selected policy not a regular blob in each requested policy revision"
            )
    paths = []
    artifacts = []
    rules = {}
    results = []
    total = Counter()
    n_ran = 0
    executable = shutil.which(args.executable)
    if executable is None:
        raise MappingError(f"Ruff executable unavailable: {args.executable}")
    executable = str(Path(executable).resolve(strict=True))
    with tempfile.TemporaryDirectory(prefix="notebook-linemap-") as tmp:
        view = Path(tmp) / "project"
        view.mkdir()
        home = Path(tmp) / "home"
        home.mkdir()
        # Use one virtual path prefix for both sides, including when a policy differs.
        # No repository checkout content or inherited Ruff output/config environment is used.
        blobs = {sha: blob(sha) for sha in {base_policy, head_policy} if sha}
        proc = {
            "cwd": str(view),
            "env": {
                "HOME": str(home),
                "XDG_CONFIG_HOME": str(home),
                "XDG_CACHE_HOME": str(home),
                "PATH": os.defpath,
                "LC_ALL": "C",
                "NO_COLOR": "1",
            },
        }
        active = None
        if selected:
            # Validate both declared policies even when no notebook content changes.
            for sha, raw in blobs.items():
                policy(view, selected, raw)
                probe = subprocess.run(
                    [
                        executable,
                        "check",
                        "--no-cache",
                        "--output-format=json",
                        "--config",
                        str(view / selected),
                        "--stdin-filename",
                        str(view / "__policy_validation__.ipynb"),
                        "-",
                    ],
                    input=b'{"nbformat":4,"nbformat_minor":5,"metadata":{},"cells":[]}',
                    capture_output=True,
                    check=False,
                    **proc,
                )
                if probe.returncode not in (0, 1):
                    raise MappingError(
                        "Ruff rejected committed policy: "
                        + probe.stderr.decode("utf-8", "replace").strip()
                    )
                active = sha

        def lint(data, path, policy_sha):
            nonlocal active
            policy_args = ["--isolated"]
            if selected:
                if active != policy_sha:
                    policy(view, selected, blobs[policy_sha])
                    active = policy_sha
                policy_args = ["--config", str(view / selected)]
            book = NotebookMap(data)
            it = _lint(
                view / path,
                data,
                book,
                SimpleNamespace(
                    select=args.select,
                    executable=executable,
                    policy_args=policy_args,
                    process_options=proc,
                ),
            )
            return book, it

        for left, right, kind in pairs(old, new):
            entry = {
                "basePath": left,
                "headPath": right,
                "pairing": kind,
                "baseBlob": old.get(left),
                "headBlob": new.get(right),
            }
            paths.append(entry)
            if right is None:
                entry["coverage"] = "removed_path_not_linted"
                continue
            if (
                left == right
                and old.get(left) == new[right]
                and base_policy == head_policy
                and not args.include_matched
            ):
                entry["coverage"] = "identical_input_path_and_policy"
                continue
            new_data = blob(new[right])
            nm, items = lint(new_data, right, head_policy)
            n_ran += 1
            if left is None:
                ds = [
                    ("needs_review", "no proven baseline path; addition or edited move")
                ] * len(items)
                entry["baselineFindings"] = None
            else:
                old_data = new_data if old[left] == new[right] else blob(old[left])
                om, prior = lint(old_data, left, base_policy)
                n_ran += 1
                ds = compare(om, prior, nm, items)
                entry["baselineFindings"] = len(prior)
            uri = quote(right, safe="/")
            idx = len(artifacts)
            artifacts.append(
                {
                    "location": {"uri": uri},
                    "hashes": {"sha-256": hashlib.sha256(new_data).hexdigest()},
                }
            )
            counts = Counter(d[0] for d in ds)
            total.update(counts)
            entry.update(
                coverage="linted", headFindings=len(items), dispositions=dict(counts)
            )
            for d, (state, reason) in zip(items, ds):
                if state != "matched" or args.include_matched:
                    results.append(
                        report_finding(d, nm, uri, idx, rules, state, reason)
                    )
    summary = {
        "baseCommit": a,
        "headCommit": b,
        "policy": mode,
        "policyFile": selected,
        "basePolicyBlob": base_policy,
        "headPolicyBlob": head_policy,
        "selectedPolicyChanged": bool(
            selected and po.get(selected) != pn.get(selected)
        ),
        "otherChangedPolicyPaths": other_policies,
        "scopedRules": sorted(selectors),
        "baseSubmodulesNotTraversed": so,
        "headSubmodulesNotTraversed": sn,
        "scope": "Root repository tracked notebook blobs; one selected policy, not a checkout-wide Ruff invocation. Other source files and local settings are not loaded.",
        "lintRuns": n_ran,
        "policyValidationRuns": len(blobs),
        "dispositions": dict(total),
        "paths": paths,
    }
    run = {
        "tool": {
            "driver": {
                "name": "Ruff via notebook-linemap git-delta",
                "informationUri": "https://docs.astral.sh/ruff/",
                "rules": list(rules.values()),
            }
        },
        "columnKind": "unicodeCodePoints",
        "artifacts": artifacts,
        "results": results,
        "properties": {"gitComparison": summary},
    }
    rc = int(
        args.fail_on_findings and total["new_observation"] + total["needs_review"] > 0
    )
    return {
        "version": "2.1.0",
        "$schema": "https://json.schemastore.org/sarif-2.1.0.json",
        "runs": [run],
    }, rc


def add_parser(subs):
    p = subs.add_parser(
        "git-delta",
        help="compare tracked notebook blobs in two immutable local Git trees",
    )
    p.add_argument("--repo", type=Path, default=Path.cwd())
    p.add_argument("--base", required=True)
    p.add_argument("--head", required=True)
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument(
        "--isolated", action="store_true", help="ignore repository Ruff policies"
    )
    g.add_argument(
        "--policy-file",
        help="portable root ruff.toml, .ruff.toml, or pyproject.toml from Git",
    )
    p.add_argument("--policy-revisions", choices=["head", "each"], default="head")
    p.add_argument("--select", default="F821")
    p.add_argument("--max-blob-mib", type=int, default=128)
    p.add_argument("--fail-on-findings", action="store_true")
    p.add_argument("--include-matched", action="store_true")
    p.add_argument("--executable", default="ruff")
    p.set_defaults(func=run)
