"""`glimmer stamped`: look for evidence of the STAMPED reproducibility principles (0.3.0).

This reports evidence, not compliance. A requirement that software cannot judge is listed
for a person to review. Principles: https://github.com/stamped-principles/stamped-principles-schema
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path, PurePosixPath
import re
import subprocess
from typing import Any, Optional

from glimmer.tools.containers import registered_image
from glimmer.tools.doctor import _run_coverage
from glimmer.tools.importers import _license_fields
from glimmer.tools.run import SUCCESS
from glimmer.tools.sync import _project_root_for, _utc_now_iso, _write_md_sidecar, sync_rokb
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


_SHA256_RE = re.compile(r"(sha256:)?[0-9a-f]{64}", re.I)


def _is_sha256(value: Any) -> bool:
    return isinstance(value, str) and bool(_SHA256_RE.fullmatch(value))


def _is_pinned(pin: dict) -> bool:
    return (_is_sha256(pin.get("sha256")) or _is_sha256(pin.get("expected-hash"))
            or bool(re.fullmatch(r"[0-9a-f]{40}", str(pin.get("datalad-commit-sha") or "")))
            or bool(re.fullmatch(r"(SHA256|MD5)E?-s\d+--[0-9a-f]{32,64}\S*", str(pin.get("datalad-annex-key") or ""))))


def _is_tracked(root: Path, name: Any) -> bool:
    """The container's image and its registration are both committed in its dataset."""
    try:
        image = registered_image(root, str(name))
    except LookupError:
        return False
    dataset = root / str(name).rpartition("/")[0]
    files = [".datalad/config", str(image.relative_to(dataset))]
    return (_git(dataset, "ls-files", "--error-unmatch", "--", *files) is not None
            and _git(dataset, "diff", "--quiet", "HEAD", "--", *files) is not None)


def _license_text(dataset: dict) -> str:
    metrics = dataset.get("metrics")
    return str((metrics.get("license") if isinstance(metrics, dict) else None) or dataset.get("license") or "").strip()


def _git(root: Path, *args: str) -> Optional[str]:
    out = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True)
    return out.stdout if out.returncode == 0 else None


JUDGMENTS = ("met", "not-met", "not-applicable")


def _load(rokb: Path) -> dict[str, tuple[Path, dict, str]]:
    if not (rokb / "_glimmer-index.json").is_file():
        raise FileNotFoundError(f"No _glimmer-index.json found in {rokb}")
    nodes = {}
    for path in iter_sidecar_paths(rokb):
        fm, body = read_sidecar(path)
        if fm.get("id"):
            nodes[fm["id"]] = (path, fm, body)
    return nodes


def _targets(fm: dict, *kinds: str) -> set[str]:
    return {str(e.get("target")) for e in fm.get("edges") or [] if isinstance(e, dict) and e.get("type") in kinds}


def _members(nodes: dict[str, tuple[Path, dict, str]], program: str) -> dict[str, tuple[Path, dict, str]]:
    """Nodes in a program or its subprojects. A graph with one program belongs to it entirely."""
    programs = {n for n, (_, fm, _) in nodes.items() if fm.get("type") == "program"}
    if programs == {program}:
        return nodes
    family = {program}
    while more := {p for p in programs - family if _targets(nodes[p][1], "part-of") & family}:
        family |= more
    listed = set().union(*(_targets(nodes[p][1], "includes-dataset", "includes-experiment") for p in family))
    members = {n for n, v in nodes.items() if n in family | listed or _targets(v[1], "in-program") & family}
    # Runs and results also belong to a study through their experiment.
    return {n: v for n, v in nodes.items()
            if n in members or v[1].get("experiment") in members or _targets(v[1], "supports-experiment") & members}


def check_stamped(rokb: Path, project_root: Optional[Path] = None, program: Optional[str] = None) -> dict[str, Any]:
    rokb = Path(rokb).resolve()
    nodes = _load(rokb)
    where = {n: fm.get("output-path") or fm.get("datalad-relative-path") for n, (_, fm, _) in nodes.items()}
    root = Path(project_root).resolve() if project_root else _project_root_for(rokb)
    stored: dict[str, Any] = {}
    if program:
        if program not in nodes or nodes[program][1].get("type") != "program":
            raise LookupError(f"`{program}` is not a program node in {rokb}")
        saved = nodes[program][1].get("stamped")
        stored = saved if isinstance(saved, dict) else {}
        nodes = _members(nodes, program)
    of_type = lambda kind: [fm for _, fm, _ in nodes.values() if fm.get("type") == kind]
    runs = [r for r in of_type("run-record") if str(r.get("status") or "").lower() in ("executed", "failed")]
    datasets = of_type("dataset")
    pins = lambda key: [p for r in runs for p in (r.get(key) if isinstance(r.get(key), list) else []) if isinstance(p, dict)]
    ins, outs = pins("inputs"), pins("outputs")
    found: dict[str, tuple[str, str]] = {}

    def share(code: str, good: int, total: int, what: str, best: str = "found") -> None:
        status = "none" if not total else "missing" if not good else best if good == total else "partial"
        found[code] = (status, f"{good} of {total} {what}" if total else f"no {what.split(' ')[0]} to check")

    # Several checks stop at "partial": declared files can be tested, undeclared ones cannot.
    paths = [str(p.get("path") or p.get("output-path") or where.get(p.get("node")) or "") for p in ins + outs] + [str(r["workflow-script"]) for r in runs if r.get("workflow-script")]
    inside = [p for p in paths if p and not PurePosixPath(p).is_absolute() and ".." not in PurePosixPath(p).parts]
    share("S.1", len(inside), len(paths), "declared files are inside the project; undeclared files cannot be seen", best="partial")

    licensed = [d for d in datasets if _license_text(d)]
    known = [d for d in licensed if _license_fields(re.split(r",\s*", _license_text(d)))["license_status"] == "recognized"]
    names = {f"{stem}{ext}" for stem in ("license", "licence", "copying") for ext in ("", ".md", ".txt", ".rst")}
    has_file = (any(p.is_file() and p.name.lower() in names and p.read_bytes().strip() for p in root.iterdir())
                or any((root / "LICENSES").glob("*.txt")))
    found["S.2"] = ("partial" if has_file or licensed else "missing",
                    f"{'LICENSE file' if has_file else 'no LICENSE file'}; {len(licensed)} of {len(datasets)} datasets state a license")
    share("D.3", len(known), len(datasets), "datasets have an SPDX license")

    share("T.1", sum(map(_is_pinned, ins + outs)), len(ins + outs), "declared files have a valid hash", best="partial")
    # Ask about this graph, so that a repository further up the folder tree earns no credit.
    changes = _git(root, "status", "--porcelain", "--", ".")
    if changes is None or _git(rokb, "ls-files", "--error-unmatch", "_glimmer-index.json") is None:
        found["T.2"] = found["T.3"] = ("missing", "this graph is not committed to Git")
    else:
        datalad = _git(root, "config", "--file", ".datalad/config", "datalad.dataset.id") is not None
        found["T.2"] = ("found" if datalad else "partial", "DataLad dataset" if datalad else "Git only; large data is not covered")
        n = len(changes.splitlines())
        # A clean tree shows nothing is pending, not that every past edit was explained.
        found["T.3"] = ("partial", f"{n} uncommitted changes" if n else "all changes are committed; reasons for manual edits are not checked")
    share("T.4", sum(bool(r.get("provenance-engine")) for r in runs), len(runs), "runs were recorded by software")
    contained = [r for r in runs if r.get("container-image") and _is_sha256(r.get("container-digest"))]
    share("T.5", sum(_is_sha256(r.get("workflow-definition-sha")) for r in contained), len(runs), "runs pin both the script and the container")
    share("P.1", len(contained), len(runs), "runs used a pinned container; what it reads from the computer is not checked", best="partial")
    share("P.2", len(contained), len(runs), "runs name their container and its hash")
    share("P.3", sum(_is_tracked(root, r["container-image"]) for r in contained), len(runs), "runs use a container whose image is committed; its recipe is not checked", best="partial")

    coverage = _run_coverage(nodes)
    share("A.1", coverage["derivatives"] - len(coverage["without-run-record"]), coverage["derivatives"], "results have a run-record; use `glimmer rerun` to test them", best="partial")
    worked = [r for r in runs if r.get("command") and isinstance(r.get("replay-verdict"), dict) and r["replay-verdict"].get("verdict") in SUCCESS]
    share("A.2", len(worked), len(runs), "runs store a command that worked when last recorded")
    share("D.1", sum(bool(d.get("data-remote")) for d in datasets), len(datasets), "datasets say where to download them; downloads were not tested", best="partial")

    items = []
    for code, level, text, action in PRINCIPLES:
        status, evidence = found.get(code, ("review", "needs a person to judge"))
        items.append({"code": code, "level": level, "principle": text, "status": status, "evidence": evidence,
                      **({} if status == "found" else {"next": action}),
                      **{k: v for k, v in (stored.get(code.replace(".", "")) or {}).items() if k.startswith("judg")}})
    counts = {s: sum(i["status"] == s for i in items) for s in ("found", "partial", "missing", "none", "review")}
    return {"principles-version": PRINCIPLES_VERSION, "project-root": str(root), "program": program,
            "nodes-checked": len(nodes), "counts": counts, "must-open": _must_open(items), "items": items}


def _must_open(items: list[dict[str, Any]]) -> list[str]:
    """`must` requirements that are unsettled. A person's judgment outranks the automatic check."""
    settled = lambda i: i["judgment"] != "not-met" if i.get("judgment") else i["status"] == "found"
    return [i["code"].replace(".", "") for i in items if i["level"] == "must" and not settled(i)]


def write_stamped(rokb: Path, report: dict[str, Any], judgments: dict[str, dict[str, str]]) -> dict[str, Any]:
    """Store the report on its program node, one field per requirement. Earlier judgments are kept."""
    rokb = Path(rokb).resolve()
    path, fm, body = _load(rokb)[report["program"]]
    if path.is_symlink():
        raise ValueError(f"{path} is a link, probably locked by git-annex; unlock it first")
    for item in report["items"]:
        item.update(judgments.get(item["code"], {}))
    report["must-open"] = _must_open(report["items"])
    head = _git(Path(report["project-root"]), "rev-parse", "HEAD")
    fm["stamped"] = {
        "principles-version": report["principles-version"],
        "checked-at": _utc_now_iso(),
        **({"checked-commit": head.strip()} if head else {}),
        "must-open": report["must-open"],
        **{i["code"].replace(".", ""): {k: v for k, v in i.items() if k in ("status", "evidence") or k.startswith("judg")}
           for i in report["items"]},
    }
    _write_md_sidecar(path, fm, body)
    sync_rokb(rokb)
    return report


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(
        prog="glimmer stamped",
        description="Look for evidence of the STAMPED reproducibility principles. Reports evidence, not compliance.",
    )
    ap.add_argument("rokb", help="path to a Glimmer RO-KB directory")
    ap.add_argument("--project-root", type=Path, default=None, help="explicit project directory")
    ap.add_argument("--program", default=None, help="study to check (needed when the graph has several and you use --write)")
    ap.add_argument("--write", action="store_true", help="store the result on the program node, one field per requirement")
    ap.add_argument("--judge", action="append", default=[], metavar="CODE=JUDGMENT",
                    help=f"record a person's decision, e.g. M.3=met ({', '.join(JUDGMENTS)}); needs --by and --write")
    ap.add_argument("--by", default=None, help="who made the --judge decisions (persona node ID or ORCID)")
    ap.add_argument("--note", default=None, help="reason for the --judge decisions")
    ap.add_argument("--json", action="store_true", dest="as_json", help="emit machine-readable JSON")
    args = ap.parse_args(argv)
    codes = {code for code, *_ in PRINCIPLES}
    judgments = {}
    for spec in args.judge:
        code, _, value = spec.partition("=")
        if code not in codes or value not in JUDGMENTS:
            ap.error(f"--judge `{spec}`: use CODE=JUDGMENT, such as M.3=met")
        judgments[code] = {"judgment": value, "judged-by": args.by, "judged-on": _utc_now_iso()[:10],
                           **({"judgment-note": args.note} if args.note else {})}
    if judgments and not (args.by and args.write):
        ap.error("--judge needs --by and --write")
    try:
        program = args.program
        if args.write and not program:
            programs = sorted(n for n, (_, fm, _) in _load(Path(args.rokb).resolve()).items() if fm.get("type") == "program")
            if len(programs) != 1:
                ap.error(f"--write needs --program; this graph has: {', '.join(programs) or 'no program nodes'}")
            program = programs[0]
        report = check_stamped(Path(args.rokb), args.project_root, program)
        if args.write:
            report = write_stamped(Path(args.rokb), report, judgments)
    except (FileNotFoundError, LookupError, ValueError) as exc:
        ap.error(str(exc))
    if args.as_json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
        return 0
    c = report["counts"]
    print(f"STAMPED {report['principles-version']} evidence: {c['found']} found | {c['partial']} partial | {c['missing']} missing | {c['none']} nothing to check | {c['review']} need a person")
    mark = {"found": "✓", "partial": "~", "missing": "✗", "none": "-", "review": "?"}
    for i in report["items"]:
        print(f"  {mark[i['status']]} {i['code']} ({i['level']}) {i['principle']}: {i['evidence']}")
        if i.get("judgment"):
            print(f"        judged {i['judgment']} by {i.get('judged-by')} on {i.get('judged-on')}")
        elif "next" in i and i["level"] == "must":
            print(f"        next: {i['next']}")
    print(f"Open `must` items: {', '.join(report['must-open']) or 'none'}")
    if args.write:
        print(f"Saved to `{report['program']}`.")
    print("This is evidence, not a compliance certificate.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
