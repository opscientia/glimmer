#!/usr/bin/env python3
"""Public SHA-256 pre-registration helper (`glimmer prereg`).

Computes a canonical pre-registration digest over:
  - the target `experiment` sidecar (canonicalized front-matter + body, excluding mutable prereg fields),
  - all linked `type: review` nodes' `required-controls` and `prompt-sha256`,
  - current git HEAD (if inside a git repository),

and prints copy-pasteable public timestamp commands (`git tag -s ...` and OSF deposit snippet)
so commitments are publicly timestamped rather than private local hashes.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import subprocess
import sys
from typing import Any, Optional

import yaml

from glimmer.tools.sync import _project_root_for, sync_rokb
from glimmer.tools.validate import iter_sidecar_paths, read_sidecar


def _git_head(project_root: Path) -> Optional[str]:
    if not (project_root / ".git").exists():
        return None
    try:
        rc = subprocess.run(
            ["git", "-C", str(project_root), "rev-parse", "HEAD"],
            capture_output=True, text=True, timeout=5.0,
        )
        return rc.stdout.strip() if rc.returncode == 0 and rc.stdout.strip() else None
    except (OSError, subprocess.SubprocessError):
        return None


def compute_prereg_bundle(
    rokb: Path,
    experiment_id: str,
    *,
    project_root: Optional[Path] = None,
) -> dict[str, Any]:
    """Compute canonical pre-registration SHA-256 over experiment + linked review controls + git HEAD."""
    rokb = Path(rokb).resolve()
    proj_root = Path(project_root).resolve() if project_root else _project_root_for(rokb)

    exp_path: Optional[Path] = None
    exp_fm: Optional[dict[str, Any]] = None
    exp_body: str = ""
    reviews: list[dict[str, Any]] = []

    for p in iter_sidecar_paths(rokb):
        try:
            fm, body = read_sidecar(p)
        except ValueError:
            continue
        nid = str(fm.get("id") or p.stem)
        if nid == experiment_id:
            exp_path, exp_fm, exp_body = p, fm, body
        if fm.get("type") == "review":
            targets = {
                str(e.get("target"))
                for e in (fm.get("edges") or [])
                if isinstance(e, dict) and e.get("target")
            }
            if experiment_id in targets:
                reviews.append({
                    "id": nid,
                    "review-mode": str(fm.get("review-mode") or ""),
                    "prompt-sha256": str(fm.get("prompt-sha256") or ""),
                    "required-controls": [str(c) for c in (fm.get("required-controls") or [])],
                    "adjudication": str(fm.get("adjudication") or ""),
                })

    if exp_path is None or exp_fm is None:
        raise KeyError(f"Experiment node '{experiment_id}' not found in {rokb}")
    if exp_fm.get("type") != "experiment":
        raise ValueError(f"Node '{experiment_id}' has type '{exp_fm.get('type')}', expected 'experiment'")

    reviews.sort(key=lambda r: r["id"])
    git_head = _git_head(proj_root)

    # Canonicalize experiment front-matter excluding fields written by prereg or lifecycle execution
    clean_fm = {
        k: v for k, v in exp_fm.items()
        if k not in ("prereg-commit", "prereg-sha256", "provenance-hash", "modified", "status")
    }
    payload = {
        "experiment-id": experiment_id,
        "experiment-frontmatter": clean_fm,
        "experiment-body": exp_body.strip(),
        "linked-reviews": reviews,
        "git-head": git_head,
    }
    canonical_bytes = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")
    digest = hashlib.sha256(canonical_bytes).hexdigest()

    date_slug = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    tag_name = f"prereg-{experiment_id}-{date_slug}"
    git_tag_cmd = f'git tag -s {tag_name} -m "glimmer-prereg:{experiment_id} sha256:{digest}" && git push origin {tag_name}'
    osf_snippet = (
        f'osf -p <OSF_PROJECT_ID> upload -f <(printf "experiment={experiment_id}\\nsha256={digest}\\ngit_head={git_head or "none"}\\n") '
        f'prereg/{tag_name}.txt'
    )

    return {
        "experiment-id": experiment_id,
        "experiment-path": str(exp_path),
        "project-root": str(proj_root),
        "git-head": git_head,
        "linked-reviews-count": len(reviews),
        "linked-reviews": reviews,
        "required-controls": [c for r in reviews for c in r["required-controls"]],
        "prereg-sha256": f"sha256:{digest}",
        "digest-hex": digest,
        "suggested-tag": tag_name,
        "git-tag-command": git_tag_cmd,
        "osf-deposit-command": osf_snippet,
    }


def write_prereg_to_sidecar(
    rokb: Path,
    bundle: dict[str, Any],
    *,
    commit_ref: Optional[str] = None,
) -> Path:
    """Record `prereg-sha256` and `prereg-commit` into the experiment sidecar and sync RO-KB."""
    exp_path = Path(bundle["experiment-path"])
    fm, body = read_sidecar(exp_path)
    fm["prereg-sha256"] = bundle["prereg-sha256"]
    ref = commit_ref or bundle.get("git-head") or bundle["suggested-tag"]
    fm["prereg-commit"] = str(ref)
    fm["modified"] = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    rendered = "---\n" + yaml.safe_dump(fm, sort_keys=False, allow_unicode=True).strip() + "\n---\n"
    if body:
        rendered += "\n" + body.lstrip("\n")
    exp_path.write_text(rendered, encoding="utf-8")
    sync_rokb(Path(rokb).resolve())
    return exp_path


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(
        prog="glimmer prereg",
        description="Compute a canonical SHA-256 pre-registration digest and public timestamp command for an experiment.",
    )
    ap.add_argument("rokb", help="path to a Glimmer RO-KB directory")
    ap.add_argument("experiment_id", help="target experiment node ID")
    ap.add_argument("--project-root", type=Path, default=None, help="explicit git/project root")
    ap.add_argument("--write", action="store_true", help="write prereg-sha256 & prereg-commit into the experiment sidecar and sync")
    ap.add_argument("--commit-ref", default=None, help="explicit public timestamp URL/tag/SHA to record with --write")
    ap.add_argument("--tag", action="store_true", help="create a local annotated git tag for the pre-registration digest")
    ap.add_argument("--json", action="store_true", dest="as_json", help="emit machine-readable JSON")
    args = ap.parse_args(argv)

    try:
        bundle = compute_prereg_bundle(Path(args.rokb), args.experiment_id, project_root=args.project_root)
    except (KeyError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    tag_created = False
    if args.tag:
        proj_root = Path(bundle["project-root"])
        if (proj_root / ".git").exists():
            msg = f"glimmer-prereg:{bundle['experiment-id']} {bundle['prereg-sha256']}"
            rc = subprocess.run(
                ["git", "-C", str(proj_root), "tag", "-a", bundle["suggested-tag"], "-m", msg],
                capture_output=True, text=True, timeout=10.0,
            )
            tag_created = rc.returncode == 0
            if not tag_created:
                print(f"warning: git tag failed: {rc.stderr.strip()}", file=sys.stderr)
        else:
            print("warning: --tag requested but project root is not a git repository.", file=sys.stderr)

    written = False
    if args.write:
        ref = args.commit_ref or (bundle["suggested-tag"] if tag_created else bundle.get("git-head"))
        write_prereg_to_sidecar(Path(args.rokb), bundle, commit_ref=ref)
        written = True

    bundle["tag-created"] = tag_created
    bundle["sidecar-updated"] = written

    if args.as_json:
        print(json.dumps(bundle, indent=2, ensure_ascii=False))
    else:
        print(f"Glimmer Pre-Registration Digest ({bundle['experiment-id']}):")
        print(f"  prereg-sha256:    {bundle['prereg-sha256']}")
        print(f"  git-head:         {bundle['git-head'] or '(not a git repo)'}")
        print(f"  linked-reviews:   {bundle['linked-reviews-count']} ({len(bundle['required-controls'])} required control(s))")
        if written:
            print(f"  sidecar-updated:  {bundle['experiment-path']} (synced)")
        if tag_created:
            print(f"  local-tag:        {bundle['suggested-tag']} (push to publish timestamp)")
        print("\nPublic Timestamp Commands (copy & run):")
        print(f"  Git signed tag:   {bundle['git-tag-command']}")
        print(f"  OSF deposit:      {bundle['osf-deposit-command']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
