"""`glimmer stamped`: look for evidence of the STAMPED reproducibility principles (0.3.0).

This reports evidence, not compliance. A requirement that software cannot judge is listed
for a person to review. Principles: https://github.com/stamped-principles/stamped-principles-schema
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path, PurePosixPath
import subprocess
from typing import Any, Optional

from glimmer.tools.containers import registered_image
from glimmer.tools.doctor import _run_coverage
from glimmer.tools.sync import _project_root_for
from glimmer.tools.validate import iter_sidecar_paths, read_sidecar

PRINCIPLES_VERSION = "0.3.0"
# (code, level, our paraphrase, what to do or review)
PRINCIPLES = (
    ("S.1", "must", "Everything needed is inside one project", "Move outside files in, or link them as DataLad subdatasets"),
    ("S.2", "must", "Licenses travel with the content", "Add a LICENSE file, and record a license for each dataset"),
    ("T.1", "must", "Every component has a content identifier", "Record runs with `glimmer run --experiment`"),
    ("T.2", "should", "One content-addressed version control system", "Use DataLad: `datalad create -c text2git --force`"),
    ("T.3", "must", "Every change is recorded", "Commit your changes, and explain manual edits in the commit message"),
    ("T.4", "should", "Code-driven changes are recorded by software", "Record runs with `glimmer run --experiment`"),
    ("T.5", "must", "Records include the version of every component", "Run in a container: `glimmer run --container-name`"),
    ("A.1", "must", "Instructions cover every result", "Record a run for each result listed by `glimmer doctor`"),
    ("A.2", "should", "Procedures can be executed", "Give each run-record its command"),
    ("M.1", "should", "The project is modular", "Check that data, code and results are sensibly separated"),
    ("M.2", "may", "Components are included or linked", "Optional: link large parts as DataLad subdatasets"),
    ("M.3", "should", "Module licenses are compatible", "Check that the licenses allow the parts to be combined"),
    ("M.4", "should", "Different access rules use separate modules", "Check that restricted data is in its own dataset"),
    ("P.1", "must", "No hidden dependence on the computer", "Run in a container: `glimmer run --container-name`"),
    ("P.2", "must", "The computing environment is specified", "Run in a container: `glimmer run --container-name`"),
    ("P.3", "must", "The environment definition is version controlled", "Register the container in the project with DataLad"),
    ("E.1", "should", "Results come from temporary environments", "Check that results were made in a fresh environment"),
    ("D.1", "must", "Others can retrieve every component", "Give every dataset a `data-remote`, then test the downloads from another computer"),
    ("D.2", "should", "The environment can be rebuilt", "Check that a recipe exists for the container"),
    ("D.3", "should", "Each module has a resolvable license", "Record an SPDX license for each dataset"),
)


def _is_registered(root: Path, name: Any) -> bool:
    try:
        return bool(registered_image(root, str(name)))
    except LookupError:
        return False


def _git(root: Path, *args: str) -> Optional[str]:
    out = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True)
    return out.stdout if out.returncode == 0 else None


def check_stamped(rokb: Path, project_root: Optional[Path] = None) -> dict[str, Any]:
    rokb = Path(rokb).resolve()
    if not (rokb / "_glimmer-index.json").is_file():
        raise FileNotFoundError(f"No _glimmer-index.json found in {rokb}")
    root = Path(project_root).resolve() if project_root else _project_root_for(rokb)
    nodes: dict[str, tuple[Path, dict, str]] = {}
    for path in iter_sidecar_paths(rokb):
        fm, body = read_sidecar(path)
        if fm.get("id"):
            nodes[fm["id"]] = (path, fm, body)
    of_type = lambda kind: [fm for _, fm, _ in nodes.values() if fm.get("type") == kind]
    runs = [r for r in of_type("run-record") if str(r.get("status") or "").lower() == "executed"]
    datasets = of_type("dataset")
    pins = lambda key: [p for r in runs for p in (r.get(key) if isinstance(r.get(key), list) else []) if isinstance(p, dict)]
    ins, outs = pins("inputs"), pins("outputs")
    found: dict[str, tuple[str, str]] = {}

    def share(code: str, good: int, total: int, what: str, best: str = "found") -> None:
        status = "missing" if not good else best if good == total else "partial"
        found[code] = (status, f"{good} of {total} {what}" if total else f"no {what.split(' ')[0]} to check")

    paths = [str(p.get("path") or p.get("output-path") or "") for p in ins + outs]
    inside = [p for p in paths if p and not PurePosixPath(p).is_absolute() and ".." not in PurePosixPath(p).parts]
    share("S.1", len(inside), len(paths), "files used by runs are inside the project")

    licensed = [d for d in datasets if (d.get("metrics") or {}).get("license")]
    known = [d for d in licensed if d["metrics"].get("license_status") == "recognized"]
    has_file = any(p.is_file() for pattern in ("LICENSE*", "LICENCE*", "COPYING*") for p in root.glob(pattern)) or (root / "LICENSES").is_dir()
    complete = has_file and len(licensed) == len(datasets)
    found["S.2"] = ("found" if complete else "partial" if has_file or licensed else "missing",
                    f"{'LICENSE file' if has_file else 'no LICENSE file'}; {len(licensed)} of {len(datasets)} datasets state a license")
    share("D.3", len(known), len(datasets), "datasets have an SPDX license")

    hashed = [p for p in ins if p.get("sha256") or p.get("datalad-annex-key") or p.get("datalad-commit-sha")] + [p for p in outs if p.get("expected-hash")]
    share("T.1", len(hashed), len(ins + outs), "files used by runs have a hash")
    changes = _git(root, "status", "--porcelain")
    if changes is None:
        found["T.2"], found["T.3"] = ("missing", "not a Git repository"), ("missing", "not a Git repository")
    else:
        datalad = (root / ".datalad").is_dir()
        found["T.2"] = ("found" if datalad else "partial", "DataLad dataset" if datalad else "Git only; large data is not covered")
        n = len(changes.splitlines())
        # A clean tree shows nothing is pending, not that every past edit was explained.
        found["T.3"] = ("partial", f"{n} uncommitted changes" if n else "all changes are committed; reasons for manual edits are not checked")
    share("T.4", sum(bool(r.get("provenance-engine")) for r in runs), len(runs), "runs were recorded by software")
    contained = [r for r in runs if r.get("container-image") and r.get("container-digest")]
    share("T.5", sum(bool(r.get("workflow-definition-sha")) for r in contained), len(runs), "runs pin both the script and the container")
    share("P.1", len(contained), len(runs), "runs used a pinned container")
    share("P.2", len(contained), len(runs), "runs name their container and its hash")
    share("P.3", sum(_is_registered(root, r["container-image"]) for r in contained), len(runs), "runs use a container registered in the project")

    coverage = _run_coverage(nodes)
    share("A.1", coverage["derivatives"] - len(coverage["without-run-record"]), coverage["derivatives"], "results have a run-record")
    share("A.2", sum(bool(r.get("command")) for r in runs), len(runs), "runs store their command")
    share("D.1", sum(bool(d.get("data-remote")) for d in datasets), len(datasets), "datasets say where to download them; downloads were not tested", best="partial")

    items = []
    for code, level, text, action in PRINCIPLES:
        status, evidence = found.get(code, ("review", "needs a person to judge"))
        items.append({"code": code, "level": level, "principle": text, "status": status, "evidence": evidence,
                      **({} if status == "found" else {"next": action})})
    counts = {s: sum(i["status"] == s for i in items) for s in ("found", "partial", "missing", "review")}
    return {"principles-version": PRINCIPLES_VERSION, "project-root": str(root), "counts": counts, "items": items}


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(
        prog="glimmer stamped",
        description="Look for evidence of the STAMPED reproducibility principles. Reports evidence, not compliance.",
    )
    ap.add_argument("rokb", help="path to a Glimmer RO-KB directory")
    ap.add_argument("--project-root", type=Path, default=None, help="explicit project directory")
    ap.add_argument("--json", action="store_true", dest="as_json", help="emit machine-readable JSON")
    args = ap.parse_args(argv)
    try:
        report = check_stamped(Path(args.rokb), args.project_root)
    except FileNotFoundError as exc:
        ap.error(str(exc))
    if args.as_json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
        return 0
    c = report["counts"]
    print(f"STAMPED {report['principles-version']} evidence: {c['found']} found | {c['partial']} partial | {c['missing']} missing | {c['review']} need a person")
    mark = {"found": "✓", "partial": "~", "missing": "✗", "review": "?"}
    for i in report["items"]:
        print(f"  {mark[i['status']]} {i['code']} ({i['level']}) {i['principle']}: {i['evidence']}")
        if "next" in i and i["level"] == "must":
            print(f"        next: {i['next']}")
    print("This is evidence, not a compliance certificate.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
