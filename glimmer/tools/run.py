#!/usr/bin/env python3
"""Execute trusted local research-object run records and report bounded checks.

Inputs must match their content pins and declared validators must be available.
Registered DataLad container image files are hash-checked before invocation;
unpinned host execution requires --no-container. Commands/validators are argv
strings, not implicit shell programs. Use an explicit shell when needed.

Output checks distinguish raw byte identity, normalized content, finite numeric
agreement and structural citation/value checks. Structural success does not
verify scientific interpretation. See docs/proactive-provenance.md for the
supported formats, migration requirements and untested integration boundaries.
"""

import sys, os, json, hashlib, argparse, shutil, subprocess, xml.dom.minidom
import io, math, re, shlex, tempfile, time
from datetime import datetime, timezone
from contextlib import contextmanager
from dataclasses import dataclass, field, asdict
from functools import wraps
from pathlib import Path

import yaml

from glimmer.tools.containers import registered_image
from glimmer.tools.receipt import (
    build_run_receipt,
    compute_definition_sha256,
    write_detached_receipt,
)

try:
    import fcntl
except ImportError:  # Windows has no flock
    fcntl = None

RUNNER_VERSION = "glimmer-run 0.9.1"
SUCCESS = {"executed", "verified", "normalized-match", "reproduced-within-tolerance", "structurally-valid", "checks-passed"}
_ANNEX_KEY_RE = re.compile(r"((SHA256|MD5)(E?)-s([0-9]+)--([0-9a-fA-F]+)[^\s/]*)")


# ─────────────────────────────────────────────────────────────────────────────
# graph + hashing helpers
# ─────────────────────────────────────────────────────────────────────────────
def parse_annex_key(path) -> dict | None:
    """Parse a git-annex symlink target in <1 ms without materializing bulky files.

    Returns a dict with ``key``, ``algorithm``, ``size``, and ``digest`` (or ``None``
    when *path* is not a git-annex symlink with a hash-based key).
    """
    p = Path(path)
    if not p.is_symlink():
        return None
    try:
        target = os.readlink(p)
    except OSError:
        return None
    if "annex/objects" not in target.replace("\\", "/"):
        return None
    m = _ANNEX_KEY_RE.search(target)
    if not m:
        return None
    full_key, alg, _ext, size_s, digest = m.groups()
    expected_len = 64 if alg == "SHA256" else 32
    if len(digest) != expected_len:
        return None
    return {
        "key": full_key,
        "algorithm": alg,
        "size": int(size_s),
        "digest": digest.lower(),
    }


def _git_parent_sha(repo: Path) -> str | None:
    rc = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD^"], capture_output=True, text=True)
    return rc.stdout.strip() if rc.returncode == 0 else None


def _git_head_sha(repo_dir: Path) -> str | None:
    try:
        rc = subprocess.run(
            ["git", "-C", str(repo_dir), "rev-parse", "HEAD"],
            capture_output=True, text=True, timeout=5,
        )
        sha = rc.stdout.strip()
        if rc.returncode == 0 and re.fullmatch(r"[0-9a-fA-F]{40}", sha):
            return sha
    except (OSError, subprocess.SubprocessError):
        pass
    return None


def _is_git_regular_blob(repo_dir: Path, commit: str, rel_path: str) -> bool:
    try:
        rc = subprocess.run(
            ["git", "-C", str(repo_dir), "ls-tree", commit, "--", rel_path],
            capture_output=True, text=True, timeout=5,
        )
        return rc.returncode == 0 and rc.stdout.startswith(("100644 ", "100755 "))
    except (OSError, subprocess.SubprocessError):
        return False


def _load_project_config(workdir: Path, rokb_dir: Path) -> dict:
    for cand in (workdir / "glimmer.yaml", rokb_dir / "glimmer.yaml"):
        if cand.is_file():
            try:
                data = yaml.safe_load(cand.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    return data
            except Exception:
                pass
    return {}


def sha256_file(path) -> str:
    """Streaming SHA-256 of a file (with <1 ms SHA256E git-annex symlink fast-path), returned `sha256:<hex>`."""
    annex = parse_annex_key(path)
    if annex and annex["algorithm"] == "SHA256":
        return "sha256:" + annex["digest"]
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return "sha256:" + h.hexdigest()


def _sha256_bytes(b: bytes) -> str:
    return "sha256:" + hashlib.sha256(b).hexdigest()


def read_sidecar(path: Path):
    """Return (frontmatter_dict, body_str). Mirrors validate.read_sidecar without
    importing the validator's internals (keeps this module standalone)."""
    text = Path(path).read_text()
    if text.startswith("---\n"):
        _, fm, body = text.split("---\n", 2)
        return (yaml.safe_load(fm) or {}), body
    if text.startswith("{"):
        return json.loads(text), ""
    raise ValueError(f"{path}: sidecar must start with '---' or '{{'")


def load_graph(rokb):
    """id -> (Path, frontmatter) for every sidecar enumerated in the index."""
    rokb = Path(rokb)
    index = json.loads((rokb / "_glimmer-index.json").read_text())
    graph = {}
    for entry in index["nodes"]:
        p = rokb / entry["path"]
        fm, _ = read_sidecar(p)
        if entry["id"] in graph or fm.get("id") != entry["id"]:
            raise ValueError("duplicate index ID or sidecar ID mismatch")
        graph[entry["id"]] = (p, fm)
    return graph


def _norm(rel, run_root):
    return (Path(run_root) / rel).resolve() if rel else None


def _locate(path) -> Path:
    """Resolve a path but stop at a git-annex link, so the file keeps its own name.

    Annexed files are links to content-named objects. Following them would record the
    object's path, and would make two files with equal content look like one.
    """
    path = Path(path).absolute()
    for _ in range(40):
        path = path.parent.resolve() / path.name
        if not path.is_symlink() or "annex/objects" in os.readlink(path).replace("\\", "/"):
            break
        path = path.parent / os.readlink(path)
    return path


# ─────────────────────────────────────────────────────────────────────────────
# output normalization — so two CORRECT re-runs are not flagged on volatile bytes
# ─────────────────────────────────────────────────────────────────────────────
def normalized_hash(path):
    """(hash, normalization-label) for an output file, normalizing volatile,
    non-semantic bytes (NIfTI/GIFTI headers, JSON key order) before hashing."""
    path = Path(path)
    suf = path.name.lower()
    if suf.endswith((".nii", ".nii.gz")):
        return _nifti_hash(path)
    if suf.endswith(".gii"):
        return _gifti_hash(path)
    if suf.endswith(".json"):
        try:
            canon = json.dumps(json.loads(path.read_text()), sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
            return _sha256_bytes(canon), "json-canonical"
        except Exception:
            return sha256_file(path), "raw (json parse failed)"
    return sha256_file(path), "none"


def _nifti_hash(path):
    """Hash declared header fields, extensions, scaling and exact stored voxels.

    Avoid get_fdata(): converting int64 voxels to float64 can erase differences.
    Unavailable normalization is reported as a raw fallback, never acceptance.
    """
    try:
        import numpy as np
        import nibabel as nib
    except Exception:
        return sha256_file(path), "raw (nibabel unavailable)"
    try:
        img = nib.load(str(path))
        hdr = img.header.copy()
        for fld in ("descrip", "db_name", "aux_file"):
            try:
                hdr[fld] = b""
            except Exception:
                pass
        for fld in ("cal_min", "cal_max", "glmax", "glmin"):
            try:
                hdr[fld] = 0
            except Exception:
                pass
        proxy = img.dataobj
        data = proxy.get_unscaled() if hasattr(proxy, "get_unscaled") else np.asanyarray(proxy)
        h = hashlib.sha256()
        h.update(hdr.binaryblock)
        h.update(str(img.shape).encode())
        h.update(bytes(img.affine.astype("float64").tobytes()))
        h.update(str(img.get_data_dtype()).encode())
        h.update(repr((getattr(proxy, "slope", 1.0), getattr(proxy, "inter", 0.0))).encode())
        for extension in hdr.extensions:
            serialized = io.BytesIO()
            extension.write_to(serialized, byteswap=sys.byteorder == "big")
            h.update(serialized.getvalue())
        h.update(data.tobytes())
        return "sha256:" + h.hexdigest(), "nifti-header-zeroed"
    except Exception as e:
        return sha256_file(path), f"raw (nibabel error: {e})"


def _gifti_hash(path):
    """Serialize XML while retaining metadata with possible scientific meaning."""
    try:
        dom = xml.dom.minidom.parseString(Path(path).read_text())
        # Metadata may carry anatomical/coordinate semantics; retain it.
        return _sha256_bytes(dom.toxml().encode()), "gifti-xml-serialized"
    except Exception:
        return sha256_file(path), "raw (gifti parse failed)"


# ─────────────────────────────────────────────────────────────────────────────
# verdict dataclasses
# ─────────────────────────────────────────────────────────────────────────────
@dataclass
class RunVerdict:
    node: str
    mode: str
    status: str = "unknown"
    provenance_mode: str = ""
    tier: str = ""
    verdict: str = "error"          # executed|verified|reproduced-within-tolerance|structurally-valid|mismatch|gate-failed|inputs-unavailable|error
    environment: dict = field(default_factory=dict)
    validation_gate: dict = field(default_factory=dict)
    inputs: list = field(default_factory=list)
    outputs: list = field(default_factory=list)
    numeric_checks: list = field(default_factory=list)
    structural_checks: list = field(default_factory=list)
    command: str = ""
    exit_code: int = None
    notes: str = ""
    resources: dict = field(default_factory=dict)
    receipt_sha256: str = ""
    receipt_path: str = ""

    def to_dict(self):
        d = asdict(self)
        d["exit-code"] = d.pop("exit_code")
        d["provenance-mode"] = d.pop("provenance_mode")
        d["validation-gate"] = d.pop("validation_gate")
        d["numeric-checks"] = d.pop("numeric_checks")
        d["structural-checks"] = d.pop("structural_checks")
        r_sha = d.pop("receipt_sha256")
        r_path = d.pop("receipt_path")
        res_map = d.pop("resources")
        if res_map:
            d["resources"] = res_map
        if r_sha:
            d["receipt-sha256"] = r_sha
        if r_path:
            d["receipt-path"] = r_path
        return d


@dataclass
class EquivalenceVerdict:
    method_a: str
    method_b: str
    equivalent: bool = False
    comparisons: list = field(default_factory=list)
    notes: str = ""

    def to_dict(self):
        d = asdict(self)
        return {"method-a": d["method_a"], "method-b": d["method_b"],
                "equivalent": d["equivalent"], "comparisons": d["comparisons"], "notes": d["notes"]}


# ─────────────────────────────────────────────────────────────────────────────
# the standards gate (delegated validators)
# ─────────────────────────────────────────────────────────────────────────────
def _resolve_input_path(pin, graph, run_root):
    """Best-effort local path for an input: pin `path` → referenced node's
    output-path (derivative) / datalad-relative-path (dataset)."""
    if pin.get("path"):
        return _norm(pin["path"], run_root)
    node = graph.get(pin.get("node"))
    if not node:
        return None
    fm = node[1]
    return _norm(fm.get("output-path") or fm.get("datalad-relative-path"), run_root)


def _run_validator(standard_fm, target_path, rokb, run_root):
    """A declared standard needs an available validator; unchecked is a failure."""
    validator = standard_fm.get("validator") or {}
    if not isinstance(validator, dict):
        return False, "invalid validator declaration"
    if validator.get("kind") == "glimmer":
        rc = subprocess.run([sys.executable, str(Path(__file__).with_name("validate.py")),
                             str(Path(rokb).resolve())], capture_output=True, text=True)
        return rc.returncode in (0, 2), f"graph schema only: rc={rc.returncode}"
    command = validator.get("command")
    if not isinstance(command, str) or not command.strip():
        return False, "standard has no executable validator"
    # Substitute after tokenization so paths with spaces stay one argument.
    argv = [arg.replace("{path}", str(target_path)) for arg in shlex.split(command)]
    try:
        rc = subprocess.run(argv, cwd=run_root, capture_output=True, text=True)
    except OSError as exc:
        return False, f"validator unavailable: {exc}"
    return rc.returncode == 0, f"{argv[0]} rc={rc.returncode}"


def _verify_pin(pin, path):
    """Check actual bytes against every declared pin, without trusting availability.

    Hash-based annex keys can be checked offline. Commit pins compare a regular
    Git blob with the working file (not merely the current HEAD). Other annex
    backends and symlink blobs are unsupported and fail closed.
    """
    checks = []
    sha_pin = pin.get("sha256")
    if sha_pin is not None:
        m_sha = re.fullmatch(r"(?:sha256:)?([0-9a-fA-F]{64})", str(sha_pin).strip())
        if not m_sha:
            return False, "sha256 pin must be 64 hex chars (optionally prefixed with sha256:)"
        actual_hex = sha256_file(path).split(":", 1)[1]
        checks.append(actual_hex == m_sha.group(1).lower())
    key = pin.get("datalad-annex-key")
    if key:
        match = re.fullmatch(r"(SHA256|MD5)E?-s([0-9]+)--([0-9a-fA-F]+)(?:\..*)?", str(key))
        if not match:
            return False, "unsupported or malformed annex content key"
        algorithm, size, expected = match.groups()
        if len(expected) != (64 if algorithm == "SHA256" else 32):
            return False, "invalid annex digest length"
        digest = hashlib.new(algorithm.lower())
        with Path(path).open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
        checks.append(Path(path).stat().st_size == int(size) and digest.hexdigest() == expected.lower())
    commit = pin.get("datalad-commit-sha")
    if commit:
        if not re.fullmatch(r"[0-9a-fA-F]{40}", str(commit)):
            return False, "commit pin must be a full SHA-1 commit ID"
        git_root = subprocess.run(["git", "-C", str(Path(path).parent), "rev-parse", "--show-toplevel"],
                                  capture_output=True, text=True)
        if git_root.returncode:
            return False, "commit pin cannot be resolved outside a Git repository"
        root = Path(git_root.stdout.strip())
        object_type = subprocess.run(["git", "-C", str(root), "cat-file", "-t", str(commit)],
                                     capture_output=True, text=True)
        if object_type.returncode or object_type.stdout.strip() != "commit":
            return False, "commit pin must identify a Git commit object"
        relative = str(Path(path).resolve().relative_to(root.resolve()))
        entry = subprocess.run(["git", "-C", str(root), "ls-tree", str(commit), "--", relative],
                               capture_output=True, text=True)
        if entry.returncode or not entry.stdout.startswith(("100644 ", "100755 ")):
            return False, "commit pin does not resolve to a regular file blob"
        blob = subprocess.run(["git", "-C", str(root), "show", f"{commit}:{relative}"], capture_output=True)
        checks.append(blob.returncode == 0 and _sha256_bytes(blob.stdout) == sha256_file(path))
    return bool(checks) and all(checks), "content pins match" if checks and all(checks) else "missing or mismatched content pin"


def _datalad_get(path, run_root):
    """Try to materialize a file via datalad. Returns True if present afterwards."""
    if Path(path).exists():
        return True
    if shutil.which("datalad") is None:
        return False
    subprocess.run(["datalad", "get", str(path)], cwd=str(run_root),
                   capture_output=True, text=True)
    return Path(path).exists()


def standards_gate(run_fm, graph, rokb, run_root, *, offline, no_gate):
    gate, inputs_summary = {}, []
    pins = run_fm.get("inputs")
    if not isinstance(pins, list) or not pins:
        return False, {"error": "non-empty input pins required"}, []
    passed, seen, checked_standards = True, set(), set()
    for pin in pins:
        if not isinstance(pin, dict) or pin.get("node") not in graph:
            return False, {"error": "input node missing or unknown"}, inputs_summary
        nid = pin["node"]
        if nid in seen:
            return False, {"error": "duplicate input node"}, inputs_summary
        seen.add(nid)
        fpath = _resolve_input_path(pin, graph, run_root)
        present = bool(fpath and Path(fpath).is_file())
        if not present and not offline and fpath:
            present = _datalad_get(fpath, run_root) and Path(fpath).is_file()
        entry = {"node": nid, "path": str(fpath) if fpath else None, "available": present, "pinned": False}
        if not present:
            entry["data-liveness"] = "unreachable" if offline else "missing"
        else:
            entry["pinned"], entry["pin-check"] = _verify_pin(pin, fpath)
            entry["observed-hash"] = sha256_file(fpath)
        valid = True
        standards = {e["target"] for e in graph[nid][1].get("edges", []) if e.get("type") == "conforms-to"}
        if pin.get("conforms-to"):
            standards.add(pin["conforms-to"])
        if standards and not no_gate:
            results = {}
            for std_id in sorted(standards):
                std = graph.get(std_id, (None, {}))[1]
                if not present or std.get("type") != "standard":
                    ok, detail = False, "standard or input unavailable"
                else:
                    ok, detail = _run_validator(std, fpath, rokb, run_root)
                results[std_id] = {"valid": ok, "validator": detail}
                valid = valid and ok
                checked_standards.add(std_id)
            entry.update({"standards": results, "valid": valid})
        elif no_gate:
            entry.update({"standards": sorted(standards), "valid": None, "validator": "skipped (--no-gate)"})
        passed = passed and present and entry["pinned"] and valid
        gate[nid] = entry
        inputs_summary.append(entry)
    required = {e["target"] for e in run_fm.get("edges", []) if e.get("type") == "requires-standard"}
    if not no_gate and required - checked_standards:
        return False, {**gate, "error": "required standards need explicit input conformance bindings",
                       "unbound-standards": sorted(required - checked_standards)}, inputs_summary
    return passed, gate, inputs_summary


# ─────────────────────────────────────────────────────────────────────────────
# execution
# ─────────────────────────────────────────────────────────────────────────────
def execute(run_fm, run_root, *, no_container):
    """Use a registered, hash-checked local container image or explicit host mode.

    container-image names a DataLad registration, not an OCI image URL.
    container-digest is the raw SHA-256 of its local image file (e.g. SIF).
    """
    command = run_fm.get("command")
    if not isinstance(command, str) or not command.strip():
        return 1, "not executed", "non-empty command required"
    argv = shlex.split(command)
    if no_container:
        rc = subprocess.run(argv, cwd=run_root, capture_output=True, text=True)
        return rc.returncode, "host subprocess (--no-container; environment unpinned)", rc.stderr[-2000:]
    name = run_fm.get("container-image")
    digest = run_fm.get("sif-sha256") or run_fm.get("container-digest")
    if not name or not isinstance(digest, str) or not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
        return 1, "not executed", "registered container name and full SHA-256 required; use --no-container explicitly for host execution"
    if not shutil.which("datalad"):
        return 1, "not executed", "DataLad unavailable; no host fallback"
    # `<subdataset>/<name>` addresses an image registered in a subdataset, e.g. ReproNim/containers
    recursive = ["--recursive"] if "/" in name else []
    listing = subprocess.run(["datalad", "-f", "json", "containers-list", "-d", str(run_root), *recursive],
                             cwd=run_root, capture_output=True, text=True)
    if listing.returncode:
        return 1, "not executed", "container registration unavailable (install datalad-container); no host fallback"
    records = [json.loads(line) for line in listing.stdout.splitlines() if line.strip()]
    records = [r for r in records if r.get("name") == name and r.get("status") == "ok"]
    if len(records) != 1 or not records[0].get("path"):
        return 1, "not executed", "registered container not found or ambiguous"
    image = _norm(records[0]["path"], run_root)
    if not image.is_file() or sha256_file(image) != digest:
        return 1, "not executed", "container file unavailable or digest mismatch"
    full = ["datalad", "containers-run", "-d", str(run_root), "-n", name, "--explicit"]
    for pin in run_fm["inputs"]:
        full += ["--input", pin["path"]]
    for pin in run_fm["outputs"]:
        full += ["--output", pin["output-path"]]
    rc = subprocess.run(full + ["--", *argv], cwd=run_root, capture_output=True, text=True)
    return rc.returncode, "datalad containers-run (image file SHA-256 checked)", rc.stderr[-2000:]


# ─────────────────────────────────────────────────────────────────────────────
# verification tiers
# ─────────────────────────────────────────────────────────────────────────────
def _number(value):
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        return False


def _tol_pass(obs, exp, tol):
    if not _number(obs) or not _number(exp) or not isinstance(tol, dict):
        return False
    if any(k not in ("rel", "abs") or not _number(v) or v < 0 for k, v in tol.items()):
        return False
    difference = abs(obs - exp)
    bound = max(tol.get("abs", 0.0), tol.get("rel", 0.0) * abs(exp))
    return _number(difference) and _number(bound) and difference <= bound


def verify_byte_identical(pin, run_root):
    tier = pin.get("tier", "byte-identical")
    result = {"node": pin.get("node"), "tier": tier, "passed": False}
    out = _norm(pin.get("output-path"), run_root)
    if not out or not out.is_file():
        return {**result, "reason": "output not on disk"}
    observed, norm = normalized_hash(out) if tier == "normalized-content" else (sha256_file(out), "none")
    if tier == "normalized-content" and (norm.startswith("raw") or norm == "none"):
        return {**result, "reason": "requested normalization unavailable", "normalization": norm}
    expected = pin.get("expected-hash")
    return {**result, "expected": expected, "observed": observed, "normalization": norm,
            "passed": bool(expected) and observed == expected}


def verify_numeric(pin, run_root, tolerance):
    out = _norm(pin.get("output-path"), run_root)
    expected = pin.get("expected-values")
    failure = [{"node": pin.get("node"), "passed": False, "reason": "non-empty finite expected values and JSON object required"}]
    if not out or not out.is_file() or not isinstance(expected, dict) or not expected:
        return failure
    try:
        produced = json.loads(out.read_text())
    except (ValueError, OSError):
        return failure
    if not isinstance(produced, dict) or not isinstance(tolerance, dict):
        return failure
    qtol = tolerance.get("quantities", {})
    if not isinstance(qtol, dict):
        return failure
    checks = []
    for name, exp in expected.items():
        obs = produced.get(name)
        tol = qtol.get(name, tolerance.get("default", {}))
        checks.append({"node": pin.get("node"), "quantity": name, "expected": exp,
                       "observed": obs, "tol": tol, "passed": _tol_pass(obs, exp, tol)})
    return checks


def verify_structural(run_fm, graph, run_root=None):
    """Check fresh output traces and cited numeric evidence, not prose entailment.

    Each output JSON must carry reasoning-trace. metrics-cited maps a metric name
    to {node, value, tolerance?}; values are checked against the cited input JSON.
    Unsupported trace-only/prose assertions cannot receive structural acceptance.
    """
    result = {"passed": False, "scope": "output citations and numeric evidence only; scientific interpretation is not verified", "checks": []}
    if run_root is None or not run_fm.get("outputs"):
        return {**result, "reason": "fresh output artifacts and run root required"}
    inputs = {p["node"]: p for p in run_fm.get("inputs", [])}
    for output in run_fm["outputs"]:
        path = _norm(output.get("output-path"), run_root)
        try:
            data = json.loads(path.read_text())
            trace = data.get("reasoning-trace")
        except (OSError, ValueError, AttributeError):
            return {**result, "reason": "output must be JSON with a reasoning trace"}
        if not isinstance(trace, dict):
            return {**result, "reason": "missing output reasoning trace"}
        accessed, metrics = trace.get("nodes-accessed"), trace.get("metrics-cited")
        if (not isinstance(accessed, list) or not accessed or
                any(not isinstance(n, str) or n not in graph or n not in inputs for n in accessed) or
                not isinstance(metrics, dict) or not metrics or
                any(not isinstance(trace.get(k), str) or not trace[k].strip()
                    for k in ("model-identifier", "timestamp", "evidence-summary"))):
            return {**result, "reason": "incomplete trace, unknown citation, or citation is not a pinned input"}
        for metric, claim in metrics.items():
            if not isinstance(claim, dict) or claim.get("node") not in accessed:
                return {**result, "reason": "numeric citations require {node, value, tolerance?}"}
            source = _resolve_input_path(inputs[claim["node"]], graph, run_root)
            try:
                evidence = json.loads(source.read_text())
                observed = evidence.get(metric)
            except (OSError, ValueError, AttributeError):
                return {**result, "reason": "cited source is not a readable JSON object"}
            result["checks"].append({"node": claim["node"], "metric": metric,
                                     "observed": observed, "claimed": claim.get("value"),
                                     "passed": _tol_pass(observed, claim.get("value"), claim.get("tolerance", {}))})
        # A retriever manifest needs a verifiable snapshot, not merely a model name.
        manifest = trace.get("retriever-manifest", run_fm.get("retriever-manifest"))
        if manifest is not None:
            return {**result, "reason": "retriever snapshot verification is not implemented"}
    result["passed"] = bool(result["checks"]) and all(c["passed"] for c in result["checks"])
    return result


@contextmanager
def _project_lock(root: Path):
    """Let one run at a time use a project folder (the whole Git repository, if there is one).

    Runs that overlap commit each other's outputs, and DataLad then loses run records.
    The lock ends with the process. Agents that need to work in parallel need separate clones.
    """
    held = os.environ.get("GLIMMER_RUN_LOCK", "")
    nested = held.endswith(f":{root}") and held != f"{os.getpid()}:{root}"
    if fcntl is None or nested:  # nested: a run whose own command calls Glimmer must not wait for itself
        yield
        return
    fd = os.open(root, os.O_RDONLY)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print(f"glimmer: waiting for another run in {root}", file=sys.stderr, flush=True)
            fcntl.flock(fd, fcntl.LOCK_EX)
        inherited = os.environ.get("GLIMMER_RUN_LOCK")  # read only now: another thread may have just cleared it
        os.environ["GLIMMER_RUN_LOCK"] = f"{os.getpid()}:{root}"
        try:
            yield
        finally:
            os.environ.pop("GLIMMER_RUN_LOCK", None)
            if inherited:
                os.environ["GLIMMER_RUN_LOCK"] = inherited
    finally:
        os.close(fd)


def _one_run_at_a_time(root_arg):
    """Hold the project lock for the whole call, from reading the graph to writing it."""
    def wrap(fn):
        @wraps(fn)
        def locked(rokb, *args, **kwargs):
            from glimmer.tools.sync import _project_root_for
            graph = Path(rokb).resolve() if rokb else _autodetect_rokb(Path.cwd()).resolve()
            root = Path(kwargs[root_arg]).resolve() if kwargs.get(root_arg) else _project_root_for(graph)
            top = subprocess.run(["git", "-C", str(root), "rev-parse", "--show-toplevel"], capture_output=True, text=True)
            root = Path(top.stdout.strip()).resolve() if top.returncode == 0 else root
            if not root.is_dir():
                return fn(rokb, *args, **kwargs)
            with _project_lock(root):
                return fn(rokb, *args, **kwargs)
        return locked
    return wrap


def project_root(rokb, explicit=None):
    if explicit is not None:
        return Path(explicit).resolve()
    rokb = Path(rokb).resolve()
    # Preserve the documented .../rokb and .../research-program layouts; an index at the project root also works.
    return rokb.parent if rokb.name in ("rokb", "research-program") else rokb


def _tier(fm, pin):
    default = {"deterministic": "byte-identical", "stochastic": "numeric-tolerance", "agent-inferred": "structural"}
    return pin.get("tier", default[fm["provenance-mode"]])


@_one_run_at_a_time("run_root")
def run_node(rokb, node_id, *, mode="run", offline=False, no_container=False, no_gate=False, graph=None, run_root=None):
    """Execute a trusted local run-record; never treat missing checks as success."""
    v = RunVerdict(node=node_id, mode=mode)
    try:
        return _run_node(rokb, node_id, v, mode=mode, offline=offline, no_container=no_container,
                         no_gate=no_gate, graph=graph, run_root=run_root)
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
        v.verdict, v.notes = "error", str(exc)
        return v


def _run_node(rokb, node_id, v, *, mode, offline, no_container, no_gate, graph, run_root):
    rokb = Path(rokb).resolve()
    run_root = project_root(rokb, run_root)
    graph = load_graph(rokb) if graph is None else graph
    if mode not in ("run", "reproduce"):
        raise ValueError("unknown execution mode")
    if node_id not in graph:
        raise ValueError("node not in index")
    path, fm = graph[node_id]
    if fm.get("type") != "run-record" or fm.get("provenance-mode") not in ("deterministic", "stochastic", "agent-inferred"):
        raise ValueError("valid run-record and provenance mode required")
    if fm.get("method") not in graph or graph[fm["method"]][1].get("type") != "method":
        raise ValueError("method must resolve to a method node")
    outputs = fm.get("outputs")
    if not isinstance(outputs, list) or not outputs:
        raise ValueError("non-empty declared outputs required")
    paths = []
    for pin in outputs:
        if not isinstance(pin, dict) or pin.get("node") not in graph or graph[pin["node"]][1].get("type") != "derivative":
            raise ValueError("output must resolve to a derivative node")
        if not pin.get("output-path") or _tier(fm, pin) not in ("byte-identical", "normalized-content", "numeric-tolerance", "structural"):
            raise ValueError("output path and supported verification tier required")
        paths.append(_locate(Path(run_root) / pin["output-path"]))
    if len(set(paths)) != len(paths) or len({p["node"] for p in outputs}) != len(outputs):
        raise ValueError("duplicate output paths or nodes")
    v.status, v.provenance_mode, v.command = fm.get("status", "unknown"), fm["provenance-mode"], fm.get("command", "")
    passed, v.validation_gate, v.inputs = standards_gate(fm, graph, rokb, run_root, offline=offline, no_gate=no_gate)
    if not passed:
        v.verdict = "inputs-unavailable" if any(not p.get("available") for p in v.inputs) else "gate-failed"
        v.notes = "input availability, content pin or declared standard failed"
        return v
    # Compare names, since git-annex stores equal inputs and outputs as one object
    input_paths = {_locate(Path(run_root) / p["path"]) if p.get("path") else Path(i["path"])
                   for p, i in zip(fm["inputs"], v.inputs)}
    if input_paths.intersection(paths):
        raise ValueError("outputs must not overwrite pinned inputs")
    before = {p: p.stat() if p.exists() else None for p in paths}
    # Supply resolved explicit inputs to DataLad, including pins whose path is on the node.
    execution_fm = {**fm, "inputs": [{**p, "path": i["path"]} for p, i in zip(fm["inputs"], v.inputs)]}
    # git-annex keeps the stored object when a rerun writes the same bytes, so file times cannot
    # show that an annexed output was written again. Set its link aside and require a new file.
    links = {p: os.readlink(p) for p in paths if p.is_symlink()}
    not_written = []
    try:
        for p in links:
            p.unlink()
            before[p] = None
        v.exit_code, via, stderr = execute(execution_fm, run_root, no_container=no_container)
    finally:
        for p, target in links.items():
            if not os.path.lexists(p):
                not_written.append(p)
                p.parent.mkdir(parents=True, exist_ok=True)
                p.symlink_to(target)
            elif not p.is_symlink() and p.is_file() and (p.parent / target).is_file() \
                    and sha256_file(p) == sha256_file((p.parent / target).resolve()):
                # Same bytes written outside DataLad: put the link back so the dataset stays clean
                p.unlink()
                p.symlink_to(target)
    v.environment = {"container-digest": fm.get("container-digest"), "resolved-via": via,
                     "pinned": not no_container and v.exit_code == 0, "standards-bypassed": no_gate}
    if v.exit_code:
        v.notes = stderr
        return v
    for pin, path in zip(outputs, paths):
        if path in not_written or not path.is_file():
            v.notes = "declared output missing: " + str(pin["output-path"])
            return v
        old = before[path]
        if old and (old.st_ino, old.st_mtime_ns, old.st_size) == (path.stat().st_ino, path.stat().st_mtime_ns, path.stat().st_size):
            v.notes = "declared output was not refreshed: " + str(pin["output-path"])
            return v
        content = path.resolve()  # hash the bytes, not the digest in an annex link's name
        raw = sha256_file(content)
        h, norm = normalized_hash(content) if _tier(fm, pin) == "normalized-content" else (raw, "none")
        if _tier(fm, pin) == "normalized-content" and (norm.startswith("raw") or norm == "none"):
            v.notes = "requested normalization unavailable: " + norm
            return v
        v.outputs.append({"node": pin["node"], "output-path": pin["output-path"], "produced-hash": h,
                          "raw-hash": raw, "normalization": norm, "tier": _tier(fm, pin)})
    # A command modifying its own inputs invalidates the provenance just checked.
    if any(sha256_file(i["path"]) != i["observed-hash"] for i in v.inputs):
        v.notes = "input bytes changed during execution"
        return v
    if no_gate:
        v.verdict, v.notes = "unchecked", "standards bypassed; no verified result"
        return v
    if mode == "run":
        structural_outputs = [p for p in outputs if _tier(fm, p) == "structural"]
        if structural_outputs:
            check = verify_structural({**fm, "outputs": structural_outputs}, graph, run_root)
            v.structural_checks = [check]
            if not check["passed"]:
                v.verdict, v.notes = "mismatch", "output evidence check failed"
                return v
        v.verdict, v.tier = "executed", "execute"
        return v
    checks, tiers = [], set()
    for pin in outputs:
        tier = _tier(fm, pin); tiers.add(tier)
        if tier in ("byte-identical", "normalized-content"):
            checked = verify_byte_identical({**pin, "tier": tier}, run_root)
            checks.append(checked["passed"])
            next(o for o in v.outputs if o["node"] == pin["node"]).update(checked)
        elif tier == "numeric-tolerance":
            checked = verify_numeric(pin, run_root, fm.get("reproduction-tolerance", {}))
            v.numeric_checks.extend(checked); checks.append(all(c["passed"] for c in checked))
        else:
            checked = verify_structural({**fm, "outputs": [pin]}, graph, run_root)
            v.structural_checks.append(checked); checks.append(checked["passed"])
    v.tier = next(iter(tiers)) if len(tiers) == 1 else "mixed"
    names = {"byte-identical": "verified", "normalized-content": "normalized-match",
             "numeric-tolerance": "reproduced-within-tolerance", "structural": "structurally-valid", "mixed": "checks-passed"}
    v.verdict = names[v.tier] if checks and all(checks) else "mismatch"
    return v


def order_runs(graph, ids):
    """Order run-records so a run that regenerates another's input comes first
    (a light topological sort over consume/regenerate edges). Stable for the
    common case; rejects cycles and ambiguous producers."""
    produced_by = {}   # output node -> run-record that regenerates it
    for rid in ids:
        for e in graph[rid][1].get("edges") or []:
            if e.get("type") == "regenerates":
                target = e.get("target")
                if target in produced_by and produced_by[target] != rid:
                    raise ValueError("ambiguous producers for output node: " + str(target))
                produced_by[target] = rid
    deps = {rid: set() for rid in ids}
    for rid in ids:
        for e in graph[rid][1].get("edges") or []:
            if e.get("type") == "consumes":
                producer = produced_by.get(e.get("target"))
                if producer and producer in deps and producer != rid:
                    deps[rid].add(producer)
    ordered, seen = [], set()
    while len(ordered) < len(ids):
        progressed = False
        for rid in ids:
            if rid not in seen and deps[rid] <= seen:
                ordered.append(rid); seen.add(rid); progressed = True
        if not progressed:
            raise ValueError("cyclic run dependencies")
    return ordered


def certify_equivalence(rokb, run_record_a, run_record_b, *, tolerance=None, no_container=False):
    """Compare observed runs on matching inputs; not universal method equivalence."""
    graph = load_graph(rokb)
    fa, fb = graph[run_record_a][1], graph[run_record_b][1]
    ev = EquivalenceVerdict(method_a=fa.get("method"), method_b=fb.get("method"))
    va = run_node(rokb, run_record_a, no_container=no_container, graph=graph)
    # Snapshot content before B can overwrite an overlapping output path.
    root = project_root(rokb)
    values = []
    for output in va.outputs:
        try:
            values.append(json.loads(_norm(output["output-path"], root).read_text()))
        except (ValueError, OSError):
            values.append(None)
    vb = run_node(rokb, run_record_b, no_container=no_container, graph=graph)
    if va.verdict != "executed" or vb.verdict != "executed":
        ev.notes = f"a={va.verdict}, b={vb.verdict}"
        return ev
    if (not va.outputs or len(va.outputs) != len(vb.outputs) or
            sorted(i["observed-hash"] for i in va.inputs) != sorted(i["observed-hash"] for i in vb.inputs)):
        ev.notes = "non-empty equal output counts and identical input content required"
        return ev
    for i, (a, b) in enumerate(zip(va.outputs, vb.outputs)):
        match = a["raw-hash"] == b["raw-hash"]
        if not match and tolerance is not None:
            try:
                da, db = values[i], json.loads(_norm(b["output-path"], root).read_text())
                match = (isinstance(da, dict) and isinstance(db, dict) and bool(da) and set(da) == set(db)
                         and all(_tol_pass(da[k], db[k], tolerance.get("default", tolerance)) for k in da))
            except (ValueError, OSError, TypeError):
                match = False
        ev.comparisons.append({"a": a["output-path"], "b": b["output-path"], "passed": bool(match)})
    ev.equivalent = bool(ev.comparisons) and all(c["passed"] for c in ev.comparisons)
    ev.notes = "observed outputs on these pinned inputs only"
    return ev


# ─────────────────────────────────────────────────────────────────────────────
# writeback + manifest
# ─────────────────────────────────────────────────────────────────────────────
def write_verdict_back(rokb, node_id, verdict: RunVerdict):
    """Write `validation-gate` + `replay-verdict` (and, for forward runs, status +
    produced hashes) back into the sidecar, preserving the body."""
    path, fm = load_graph(rokb)[node_id]
    is_json = Path(path).read_text().startswith("{")
    fm, body = read_sidecar(path)
    fm["validation-gate"] = verdict.validation_gate
    fm["replay-verdict"] = {
        "verdict": verdict.verdict, "tier": verdict.tier, "runner-version": RUNNER_VERSION,
        "environment": verdict.environment, "outputs-checked": verdict.outputs,
        "numeric-checks": verdict.numeric_checks, "structural-checks": verdict.structural_checks,
        "exit-code": verdict.exit_code, "notes": verdict.notes,
    }
    if verdict.mode == "run" and verdict.verdict == "executed":
        fm["status"] = "executed"
        produced = {o["node"]: o.get("produced-hash") for o in verdict.outputs if o.get("produced-hash")}
        default_mode = fm.get("provenance-mode", "deterministic")
        for pin in fm.get("outputs") or []:
            # Establish only a missing baseline for the declared hash tier;
            # tolerance and structural tiers have separate expectations.
            tier = pin.get("tier") or ("byte-identical" if default_mode == "deterministic" else None)
            if tier in ("byte-identical", "normalized-content") and pin.get("node") in produced and not pin.get("expected-hash"):
                pin["expected-hash"] = produced[pin["node"]]
    if verdict.verdict not in SUCCESS:
        fm["status"] = "failed"
    attempt_ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    attempts = list(fm.get("attempts") or []) if isinstance(fm.get("attempts"), list) else []
    attempt_id = f"attempt-{len(attempts) + 1:03d}"
    cmd_argv = shlex.split(str(fm.get("command") or "")) if str(fm.get("command") or "").strip() else []
    sif_digest = fm.get("sif-sha256") or fm.get("container-digest")
    oci_digest = fm.get("oci-manifest-digest")
    def_sha = compute_definition_sha256(
        method_id=str(fm.get("method") or ""),
        command_argv=cmd_argv,
        provenance_mode=str(fm.get("provenance-mode") or "deterministic"),
        inputs=list(fm.get("inputs") or []),
        container_image=fm.get("container-image"),
        oci_manifest_digest=oci_digest,
        sif_sha256=sif_digest if not oci_digest else fm.get("sif-sha256"),
        workflow_definition_sha=fm.get("workflow-definition-sha"),
        code_commit=fm.get("code-commit"),
        parameters=fm.get("parameters") if isinstance(fm.get("parameters"), dict) else {},
    )
    env_kind = (
        "oci-container"
        if (oci_digest and verdict.environment.get("pinned"))
        else ("datalad-sif" if (sif_digest and verdict.environment.get("pinned")) else "host-unpinned")
    )
    rec_obj = build_run_receipt(
        attempt_id=attempt_id,
        run_record_id=node_id,
        mode=verdict.mode,
        verdict=verdict.verdict,
        definition_sha256=def_sha,
        argv=cmd_argv,
        started_at=attempt_ts,
        finished_at=attempt_ts,
        exit_code=verdict.exit_code,
        code_commit=fm.get("code-commit"),
        entrypoint=fm.get("workflow-script"),
        entrypoint_sha256=fm.get("workflow-definition-sha"),
        env_kind=env_kind,
        oci_image_ref=fm.get("container-image") if oci_digest else None,
        oci_manifest_digest=oci_digest,
        sif_sha256=sif_digest if not oci_digest else fm.get("sif-sha256"),
        datalad_container_name=fm.get("container-image") if (sif_digest and not oci_digest) else None,
        datalad_run_commit=fm.get("datalad-run-commit") or fm.get("datalad-commit-sha"),
        inputs=verdict.inputs or list(fm.get("inputs") or []),
        outputs=verdict.outputs,
    )
    r_sha, r_rel, _ = write_detached_receipt(Path(rokb).resolve(), rec_obj)
    verdict.receipt_sha256 = r_sha
    verdict.receipt_path = r_rel
    attempt_rec = {
        "attempt-id": attempt_id,
        "timestamp": attempt_ts,
        "mode": verdict.mode,
        "verdict": verdict.verdict,
        "tier": verdict.tier,
        "runner-version": RUNNER_VERSION,
        "exit-code": verdict.exit_code,
        "receipt-sha256": r_sha,
        "receipt-path": r_rel,
        "outputs-checked": verdict.outputs,
    }
    if verdict.notes:
        attempt_rec["notes"] = verdict.notes
    attempts.append(attempt_rec)
    fm["attempts"] = attempts
    if is_json:
        Path(path).write_text(json.dumps(_json_safe(fm), indent=2, allow_nan=False) + "\n")
    else:
        Path(path).write_text("---\n" + yaml.safe_dump(fm, sort_keys=False) + "---\n" + body)


def _json_safe(value):
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(v) for v in value]
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


def write_manifest(verdicts, path):
    """Report separate execution and reproduction counts; no pooled success rate."""
    summary = {"total": len(verdicts), "execution": {}, "reproduction": {}}
    for v in verdicts:
        bucket = summary["execution" if v.mode == "run" else "reproduction"]
        bucket[v.verdict] = bucket.get(v.verdict, 0) + 1
    manifest = {"glimmer-run-version": RUNNER_VERSION, "summary": summary, "runs": [v.to_dict() for v in verdicts]}
    manifest = _json_safe(manifest)
    Path(path).write_text(json.dumps(manifest, indent=2, allow_nan=False) + "\n")
    return manifest


# ─────────────────────────────────────────────────────────────────────────────
# Zero-YAML Execution Wrapper (v0.8): glimmer run [rokb] --experiment <id> -- <cmd...>
# ─────────────────────────────────────────────────────────────────────────────
CAPTURE_WATCH_DIRS = ("analysis", "out", "outputs", "results", "artifacts", "exports")


def _slug(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")
    return s or "item"


def _autodetect_rokb(cwd: Path) -> Path:
    for candidate in (cwd / "research-program", cwd / "rokb", cwd):
        if (candidate / "_glimmer-index.json").is_file():
            return candidate
    raise FileNotFoundError(
        "Could not auto-detect RO-KB (_glimmer-index.json not found in ./research-program, ./rokb, or .); pass <rokb> explicitly."
    )


def _snapshot_output_tree(workdir: Path, rokb: Path) -> dict[Path, tuple[int, int]]:
    snap: dict[Path, tuple[int, int]] = {}
    rokb_res = rokb.resolve()
    for dname in CAPTURE_WATCH_DIRS:
        d = (workdir / dname).resolve()
        if not d.is_dir() or d == rokb_res or rokb_res in d.parents:
            continue
        for p in d.rglob("*"):
            if p.is_file() and not p.name.startswith(".") and "__pycache__" not in p.parts:
                st = p.stat()
                snap[_locate(p)] = (st.st_mtime_ns, st.st_size)
    return snap


def _duct_summary(info_path: Path) -> dict:
    """Keep only measurements from a con/duct log; hostname, user and paths are dropped."""
    info = json.loads(info_path.read_text())
    summary = info.get("execution_summary") or {}
    kept = {k.replace("_", "-"): summary[k] for k in ("wall_clock_time", "peak_rss", "average_rss", "peak_pcpu", "average_pcpu", "num_samples") if summary.get(k) is not None}
    return {"collector": "con/duct", "collector-version": info.get("duct_version"), "log-schema": info.get("schema_version"), **kept}


@_one_run_at_a_time("explicit_run_root")
def capture_command_run(
    rokb: Path | None,
    *,
    experiment_id: str,
    command_argv: list[str],
    method_id: str | None = None,
    input_specs: list[str] | None = None,
    output_specs: list[str] | None = None,
    run_id: str | None = None,
    run_name: str | None = None,
    provenance_mode: str = "deterministic",
    explicit_run_root: str | None = None,
    manifest_path: str | None = None,
    backend: str = "auto",
    container_name: str | None = None,
    duct: bool = False,
) -> dict:
    """Execute `<command_argv>`, hash script + inputs + outputs, and emit/update
    canonical `derivative` and `run-record` sidecars without manual YAML authoring.

    Supports ``backend="auto"`` (delegates to ``datalad run`` / ``datalad containers-run``
    when ``workdir/.datalad`` exists and ``datalad`` is installed; otherwise runs natively),
    ``backend="datalad"`` (fails closed if DataLad is unavailable), and ``backend="native"``.
    """
    from glimmer.tools.sync import _project_root_for, _utc_now_iso, _write_md_sidecar, compute_body_hash, sync_rokb
    from glimmer.tools.validate import iter_sidecar_paths

    if not command_argv:
        raise ValueError("missing command after `--` (usage: glimmer run [rokb] --experiment <id> -- <command...>)")
    if provenance_mode not in ("deterministic", "stochastic", "agent-inferred"):
        raise ValueError(f"invalid provenance-mode: {provenance_mode}")
    if backend not in ("auto", "native", "datalad"):
        raise ValueError(f"invalid backend: {backend} (expected auto, native, or datalad)")

    cwd = Path.cwd()
    rokb_dir = Path(rokb).resolve() if rokb else _autodetect_rokb(cwd).resolve()
    if not (rokb_dir / "_glimmer-index.json").is_file():
        raise FileNotFoundError(f"No _glimmer-index.json found in {rokb_dir}")
    workdir = Path(explicit_run_root).resolve() if explicit_run_root else _project_root_for(rokb_dir)

    proj_cfg = _load_project_config(workdir, rokb_dir)
    if backend == "auto" and bool(proj_cfg.get("require-datalad") or proj_cfg.get("require_datalad")):
        backend = "datalad"

    is_datalad_ds = (workdir / ".datalad").is_dir()
    datalad_bin = shutil.which("datalad")
    if container_name and backend == "native":
        raise ValueError("--container-name requires the DataLad backend (omit --backend native)")
    if backend == "datalad" or container_name:
        if not datalad_bin:
            raise RuntimeError(
                "DataLad backend required, but `datalad` is not on PATH. "
                "Install it with `pip install 'glimmer-rokb[datalad]'` (and `brew install git-annex` / `apt install git-annex`)."
            )
        if not is_datalad_ds:
            raise RuntimeError(
                f"DataLad backend required, but `{workdir}` is not a DataLad dataset (missing `.datalad/`). "
                "Initialize one with `datalad create --force` or pass `--backend native`."
            )
        use_datalad = True
    elif backend == "auto":
        use_datalad = bool(is_datalad_ds and datalad_bin)
    else:
        use_datalad = False
    repo_head_before = _git_head_sha(workdir) if is_datalad_ds else None
    container_image = registered_image(workdir, container_name) if container_name else None
    if container_image and container_image.is_dir():
        raise ValueError(
            f"container `{container_name}` is stored as a folder, which Glimmer cannot hash yet. Nothing was run. "
            "Register a single-file image (.sif or .simg) instead."
        )
    if duct and not shutil.which("duct"):
        raise RuntimeError("`duct` is not on PATH. Install it with `pip install con-duct`.")

    # Index all current sidecars on disk
    by_id: dict[str, tuple[Path, dict, str]] = {}
    by_rel_path: dict[str, str] = {}
    for p in iter_sidecar_paths(rokb_dir):
        fm, body = read_sidecar(p)
        nid = fm.get("id")
        if not nid:
            continue
        by_id[nid] = (p, fm, body)
        for pkey in ("output-path", "datalad-relative-path"):
            if isinstance(fm.get(pkey), str) and fm[pkey].strip():
                by_rel_path[Path(fm[pkey].strip()).as_posix()] = nid

    if experiment_id not in by_id or by_id[experiment_id][1].get("type") != "experiment":
        known_exps = sorted(k for k, v in by_id.items() if v[1].get("type") == "experiment")
        hint = f" Known experiments: {', '.join(known_exps[:8])}" if known_exps else ""
        raise KeyError(f"Experiment `{experiment_id}` not found in {rokb_dir}.{hint}")

    exp_path, exp_fm, exp_body = by_id[experiment_id]
    locked = next((p for p in [rokb_dir / "_glimmer-index.json", *(v[0] for v in by_id.values())]
                   if p.is_symlink() and "annex/objects" in os.readlink(p)), None)
    if locked:
        raise RuntimeError(
            f"`{locked}` is a locked git-annex file, so Glimmer cannot update the graph. Nothing was run. "
            "Keep text in Git: `datalad run-procedure cfg_text2git`, then `git annex unannex <graph dir>` and `datalad save`."
        )
    now_iso = _utc_now_iso()

    # New nodes join the experiment's own study, never just the first one in the graph.
    programs = {n for n, v in by_id.items() if v[1].get("type") == "program"}
    member_of = {e.get("target") for e in exp_fm.get("edges") or [] if isinstance(e, dict) and e.get("type") == "in-program"} & programs
    member_of |= {p for p in programs for e in by_id[p][1].get("edges") or []
                  if isinstance(e, dict) and e.get("type") == "includes-experiment" and e.get("target") == experiment_id}
    if not member_of and len(programs) == 1:
        member_of = programs
    if not member_of and programs:
        print(f"warning: `{experiment_id}` is not linked to a program, so this run will not be either", file=sys.stderr)
    program_edges = [{"type": "in-program", "target": p} for p in sorted(member_of)]

    # Detect workflow script in command_argv
    script_path: Path | None = None
    script_rel: str | None = None
    script_sha_hex: str | None = None
    for tok in command_argv:
        if tok.startswith("-"):
            continue
        cand = _locate(workdir / tok)
        if cand.is_file() and cand.suffix.lower() in {".py", ".r", ".sh", ".jl", ".m", ".pl"}:
            script_path = cand
            try:
                script_rel = cand.relative_to(workdir).as_posix()
            except ValueError:
                script_rel = str(cand)
            script_sha_hex = sha256_file(cand).split(":", 1)[1]
            break

    # Resolve or auto-scaffold method node
    resolved_method_id = method_id
    if not resolved_method_id:
        for e in (exp_fm.get("edges") or []):
            if isinstance(e, dict) and e.get("type") in ("analyzed-by", "depends-on-method") and e.get("target") in by_id:
                if by_id[e["target"]][1].get("type") == "method":
                    resolved_method_id = e["target"]
                    break
    if not resolved_method_id:
        base_slug = _slug(Path(script_rel).stem if script_rel else experiment_id.replace("experiment-", "").replace("exp-", ""))
        resolved_method_id = f"method-{base_slug}"

    if resolved_method_id not in by_id:
        m_dir = rokb_dir / "methods"
        m_dir.mkdir(parents=True, exist_ok=True)
        m_path = m_dir / f"{resolved_method_id}.md"
        tool_name = Path(command_argv[0]).name
        py_ver = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
        m_body = f"\n# {resolved_method_id}\n\nAuto-registered execution method for `{shlex.join(command_argv)}`.\n"
        m_fm: dict = {
            "id": resolved_method_id,
            "type": "method",
            "name": f"Method: {Path(script_rel).stem if script_rel else resolved_method_id}",
            "created": now_iso,
            "modified": now_iso,
            "tool": tool_name,
            "version": py_ver if "python" in tool_name.lower() else "1.0",
            "edges": [dict(e) for e in program_edges],
        }
        if script_sha_hex:
            m_fm["workflow-definition-sha"] = script_sha_hex
        m_fm["provenance-hash"] = compute_body_hash(m_body)
        _write_md_sidecar(m_path, m_fm, m_body)
        by_id[resolved_method_id] = (m_path, m_fm, m_body)

    # Identify candidate CLI output flags (-o / --out / --output) so we don't mistake them for inputs
    cli_out_candidates: list[Path] = []
    for idx_tok, tok in enumerate(command_argv):
        if tok in ("-o", "--out", "--output", "--out-json", "--out-file") and idx_tok + 1 < len(command_argv):
            p_out = _locate(workdir / command_argv[idx_tok + 1])
            cli_out_candidates.append(p_out)
        elif tok.startswith(("--out=", "--output=")):
            val = tok.split("=", 1)[1]
            if val:
                cli_out_candidates.append(_locate(workdir / val))
    explicit_out_paths = [_locate(workdir / spec) for spec in (output_specs or [])]
    all_declared_outs = set(explicit_out_paths + cli_out_candidates)

    # Resolve inputs (explicit --input, else CLI file args, else experiment realized-by datasets, else script/experiment manifest)
    input_pins: list[dict] = []
    seen_input_nodes: set[str] = set()

    def _register_file_input(fpath: Path, explicit_node: str | None = None) -> None:
        raw_path = Path(fpath)
        annex_info = parse_annex_key(raw_path)
        fpath_res = raw_path.resolve() if raw_path.exists() else raw_path
        try:
            rel = raw_path.absolute().relative_to(workdir).as_posix() if annex_info else fpath_res.relative_to(workdir).as_posix()
        except ValueError:
            rel = str(raw_path if annex_info else fpath_res)
        nid = explicit_node or by_rel_path.get(rel)
        if not nid:
            nid = f"dataset-{_slug(raw_path.stem)}"
            if nid in by_id and by_id[nid][1].get("type") not in ("dataset", "derivative"):
                nid = f"dataset-{_slug(rel)}"
            if nid not in by_id:
                d_dir = rokb_dir / "datasets"
                d_dir.mkdir(parents=True, exist_ok=True)
                d_path = d_dir / f"{nid}.md"
                d_body = f"\n# {raw_path.name}\n\nPinned input dataset at `{rel}`.\n"
                d_fm = {
                    "id": nid,
                    "type": "dataset",
                    "name": raw_path.name,
                    "created": now_iso,
                    "modified": now_iso,
                    "datalad-relative-path": rel,
                    "edges": (
                        [dict(e) for e in program_edges]
                        + [{"type": "produced-by", "target": resolved_method_id}]
                    ),
                    "provenance-hash": compute_body_hash(d_body),
                }
                _write_md_sidecar(d_path, d_fm, d_body)
                by_id[nid] = (d_path, d_fm, d_body)
                by_rel_path[rel] = nid
        if nid not in seen_input_nodes:
            seen_input_nodes.add(nid)
            pin_entry: dict = {
                "node": nid,
                "path": rel,
            }
            if annex_info:
                pin_entry["datalad-annex-key"] = annex_info["key"]
                if annex_info["algorithm"] == "SHA256":
                    pin_entry["sha256"] = "sha256:" + annex_info["digest"]
                elif raw_path.is_file():
                    pin_entry["sha256"] = sha256_file(raw_path)
            else:
                pin_entry["sha256"] = sha256_file(fpath_res)
                if repo_head_before and _is_git_regular_blob(workdir, repo_head_before, rel):
                    pin_entry["datalad-commit-sha"] = repo_head_before
            input_pins.append(pin_entry)

    for spec in (input_specs or []):
        if "=" in spec and spec.split("=", 1)[0] in by_id:
            nid_part, path_part = spec.split("=", 1)
            fp = workdir / path_part
            if not (fp.is_file() or parse_annex_key(fp)):
                raise FileNotFoundError(f"Input file not found: {path_part}")
            _register_file_input(fp, explicit_node=nid_part)
        elif spec in by_id:
            n_path, n_fm, _ = by_id[spec]
            rel_hint = n_fm.get("output-path") or n_fm.get("datalad-relative-path")
            cand_fp = (workdir / rel_hint) if rel_hint else None
            fp = cand_fp if (cand_fp and (cand_fp.is_file() or parse_annex_key(cand_fp))) else n_path.resolve()
            _register_file_input(fp, explicit_node=spec)
        else:
            fp = workdir / spec
            if not (fp.is_file() or parse_annex_key(fp)):
                raise FileNotFoundError(f"Input `{spec}` is neither an indexed node ID nor an existing file under {workdir}")
            _register_file_input(fp)

    if not input_pins:
        # Check non-script file arguments on disk
        for tok in command_argv[1:]:
            if tok.startswith("-"):
                continue
            cand = _locate(workdir / tok)
            if cand == script_path or cand in all_declared_outs:
                continue
            if cand.is_file():
                _register_file_input(cand)

    if not input_pins:
        # Check experiment realized-by / uses-dataset edges
        for e in (exp_fm.get("edges") or []):
            if isinstance(e, dict) and e.get("type") in ("realized-by", "uses-dataset") and e.get("target") in by_id:
                target_id = e["target"]
                t_path, t_fm, _ = by_id[target_id]
                rel_hint = t_fm.get("output-path") or t_fm.get("datalad-relative-path")
                fp = (workdir / rel_hint).resolve() if rel_hint and (workdir / rel_hint).is_file() else t_path.resolve()
                _register_file_input(fp, explicit_node=target_id)

    if not input_pins:
        # Self-contained simulation / synthetic script: pin script or experiment spec as a deterministic seed dataset
        seed_file = script_path if script_path is not None else exp_path
        seed_id = f"dataset-{_slug(experiment_id.replace('experiment-', '').replace('exp-', ''))}-spec"
        _register_file_input(seed_file, explicit_node=seed_id if seed_id in by_id else None)

    # Snapshot watched output directories and declared outputs before running
    before_tree = _snapshot_output_tree(workdir, rokb_dir)
    before_declared = {
        p: (p.stat().st_mtime_ns, p.stat().st_size) if p.is_file() else None
        for p in all_declared_outs
    }

    datalad_run_commit: str | None = None
    container_digest: str | None = None
    resource_usage: dict | None = None
    started_iso = _utc_now_iso()
    t0_perf = time.perf_counter()
    if use_datalad:
        if container_image:
            if not container_image.is_file():
                raise RuntimeError(f"container image `{container_name}` has no local content to hash; no run-record written")
            container_digest = sha256_file(container_image.resolve())
        exp_short_msg = _slug(experiment_id.replace("experiment-", "").replace("exp-", ""))
        dl_msg = run_name or f"glimmer: {exp_short_msg}"
        if container_name:
            exec_argv = [datalad_bin, "containers-run", "-d", str(workdir), "-n", container_name, "-m", dl_msg, "--explicit"]
            resolved_via = f"datalad containers-run ({container_name})"
        else:
            exec_argv = [datalad_bin, "run", "-d", str(workdir), "-m", dl_msg, "--explicit"]
            resolved_via = "datalad run (glimmer capture wrapper)"
        for pin in input_pins:
            rel_in = pin.get("path")
            if rel_in and not Path(rel_in).is_absolute():
                exec_argv += ["--input", rel_in]
        for out_decl in all_declared_outs:
            try:
                exec_argv += ["--output", out_decl.relative_to(workdir).as_posix()]
            except ValueError:
                pass
        exec_argv += ["--"] + list(command_argv)
        prov_engine = "datalad-containers-run" if container_name else "datalad-run"
        with tempfile.TemporaryDirectory() as logs:
            prefix = f"{logs}/duct_"
            run_argv = (["duct", "--fail-time", "0", "-p", prefix] + exec_argv) if duct else exec_argv
            proc = subprocess.run(run_argv, cwd=workdir, capture_output=True, text=True)
            if duct and Path(prefix + "info.json").is_file():
                resource_usage = _duct_summary(Path(prefix + "info.json"))
        if proc.stdout:
            sys.stdout.write(proc.stdout)
        if proc.stderr:
            sys.stderr.write(proc.stderr)
        exec_err_msg = (
            f"DataLad execution failed with exit code {proc.returncode}: {shlex.join(exec_argv)}"
            if proc.returncode != 0
            else ""
        )
        if proc.returncode == 0:
            head_after = _git_head_sha(workdir)
            # DataLad makes no commit when nothing changed; an unchanged HEAD is someone else's commit.
            datalad_run_commit = head_after if head_after != repo_head_before else None
            if datalad_run_commit and repo_head_before and _git_parent_sha(workdir) != repo_head_before:
                print("glimmer: something else committed during this run, so its DataLad commit is not recorded", file=sys.stderr)
                datalad_run_commit = None
    else:
        resolved_via = "glimmer run capture wrapper (host subprocess)"
        prov_engine = "glimmer-native"
        with tempfile.TemporaryDirectory() as logs:
            prefix = f"{logs}/duct_"
            wrapper = ["duct", "--fail-time", "0", "-p", prefix] if duct else []
            proc = subprocess.run(wrapper + list(command_argv), cwd=workdir, capture_output=True, text=True)
            if duct and Path(prefix + "info.json").is_file():
                resource_usage = _duct_summary(Path(prefix + "info.json"))
        if proc.stdout:
            sys.stdout.write(proc.stdout)
        if proc.stderr:
            sys.stderr.write(proc.stderr)
        exec_err_msg = (
            f"Command failed with exit code {proc.returncode}: {shlex.join(command_argv)}"
            if proc.returncode != 0
            else ""
        )

    wall_ms_measured = max(0, int(round((time.perf_counter() - t0_perf) * 1000)))
    finished_iso = _utc_now_iso()
    res_collector = "con-duct" if resource_usage else "wallclock"
    res_wall_ms = (
        int(round(float(resource_usage["wall-clock-time"]) * 1000))
        if (resource_usage and isinstance(resource_usage.get("wall-clock-time"), (int, float)))
        else wall_ms_measured
    )
    res_peak_rss = (
        int(resource_usage["peak-rss"])
        if (resource_usage and isinstance(resource_usage.get("peak-rss"), int))
        else None
    )

    if proc.returncode != 0:
        # Persist failed attempt (`status: failed`), mark target derivatives `execution-status: failed`,
        # and write a detached `glimmer-run-receipt/1` before raising so crashes never vanish silently.
        exp_short = _slug(experiment_id.replace("experiment-", "").replace("exp-", ""))
        artifact_short = _slug(Path(script_rel).stem if script_rel else Path(command_argv[0]).stem)
        resolved_run_id = run_id or f"run-{exp_short}-{artifact_short}"
        deriv_dir = rokb_dir / "derivatives"
        deriv_dir.mkdir(parents=True, exist_ok=True)
        failed_targets = list(explicit_out_paths) or list(cli_out_candidates)
        failed_output_pins: list[dict] = []
        if failed_targets:
            for out_p in failed_targets:
                try:
                    rel_out = out_p.relative_to(workdir).as_posix()
                except ValueError:
                    rel_out = str(out_p)
                deriv_id = by_rel_path.get(rel_out) or f"derivative-{_slug(out_p.stem)}"
                d_path = by_id[deriv_id][0] if (deriv_id in by_id and by_id[deriv_id][1].get("type") == "derivative") else (deriv_dir / f"{deriv_id}.md")
                d_body = by_id[deriv_id][2] if (deriv_id in by_id and by_id[deriv_id][1].get("type") == "derivative") else (
                    f"\n# {out_p.name}\n\nFailed output target `{rel_out}` for `{resolved_method_id}`.\n"
                )
                d_fm = dict(by_id[deriv_id][1]) if (deriv_id in by_id and by_id[deriv_id][1].get("type") == "derivative") else {
                    "id": deriv_id,
                    "type": "derivative",
                    "name": out_p.name,
                    "created": now_iso,
                    "edges": [dict(e) for e in program_edges],
                }
                d_fm.update({
                    "modified": finished_iso,
                    "status": d_fm.get("status") or "active",
                    "provenance-mode": provenance_mode,
                    "output-path": rel_out,
                    "produced-by": resolved_method_id,
                    "experiment": experiment_id,
                    "execution-status": "failed",
                    "exit-code": int(proc.returncode),
                    "provenance-hash": compute_body_hash(d_body),
                })
                _write_md_sidecar(d_path, d_fm, d_body)
                by_id[deriv_id] = (d_path, d_fm, d_body)
                by_rel_path[rel_out] = deriv_id
                failed_output_pins.append({"node": deriv_id, "output-path": rel_out})
        else:
            rel_out = f"out/{artifact_short}.failed"
            deriv_id = by_rel_path.get(rel_out) or f"derivative-{artifact_short}-failed"
            d_path = deriv_dir / f"{deriv_id}.md"
            d_body = f"\n# {deriv_id}\n\nFailed execution target for `{resolved_run_id}` (`exit {proc.returncode}`).\n"
            d_fm = {
                "id": deriv_id,
                "type": "derivative",
                "name": f"Failed output ({artifact_short})",
                "created": now_iso,
                "modified": finished_iso,
                "status": "active",
                "provenance-mode": provenance_mode,
                "output-path": rel_out,
                "produced-by": resolved_method_id,
                "experiment": experiment_id,
                "execution-status": "failed",
                "exit-code": int(proc.returncode),
                "edges": [dict(e) for e in program_edges],
                "provenance-hash": compute_body_hash(d_body),
            }
            _write_md_sidecar(d_path, d_fm, d_body)
            by_id[deriv_id] = (d_path, d_fm, d_body)
            by_rel_path[rel_out] = deriv_id
            failed_output_pins.append({"node": deriv_id, "output-path": rel_out})

        rr_dir = rokb_dir / "run-records"
        rr_dir.mkdir(parents=True, exist_ok=True)
        cmd_str = shlex.join(command_argv)
        code_commit = _git_head_sha(workdir) if script_path is not None else None
        if resolved_run_id in by_id and by_id[resolved_run_id][1].get("type") == "run-record":
            rr_path, rr_fm, rr_body = by_id[resolved_run_id]
            prior_attempts = list(rr_fm.get("attempts") or []) if isinstance(rr_fm.get("attempts"), list) else []
        else:
            rr_path = rr_dir / f"{resolved_run_id}.md"
            rr_fm = {
                "id": resolved_run_id,
                "type": "run-record",
                "name": run_name or f"Run {artifact_short} for {experiment_id}",
                "created": now_iso,
                "edges": [dict(e) for e in program_edges],
            }
            rr_body = (
                f"\n# {rr_fm['name']}\n\n"
                f"- **Experiment:** `[[{experiment_id}]]`\n"
                f"- **Method:** `[[{resolved_method_id}]]`\n"
                f"- **Command:** `{cmd_str}`\n"
            )
            prior_attempts = []

        att_id = f"attempt-{len(prior_attempts) + 1:03d}"
        def_sha = compute_definition_sha256(
            method_id=resolved_method_id,
            command_argv=list(command_argv),
            provenance_mode=provenance_mode,
            inputs=input_pins,
            container_image=container_name,
            sif_sha256=container_digest,
            workflow_definition_sha=script_sha_hex,
            code_commit=code_commit,
        )
        fail_rec = build_run_receipt(
            attempt_id=att_id,
            run_record_id=resolved_run_id,
            mode="run",
            verdict="error",
            definition_sha256=def_sha,
            argv=list(command_argv),
            started_at=started_iso,
            finished_at=finished_iso,
            exit_code=int(proc.returncode),
            code_commit=code_commit,
            entrypoint=script_rel,
            entrypoint_sha256=script_sha_hex,
            env_kind="datalad-sif" if container_digest else "host-unpinned",
            sif_sha256=container_digest,
            datalad_container_name=container_name,
            inputs=input_pins,
            outputs=[],
            resources_collector=res_collector,
            wall_ms=res_wall_ms,
            peak_rss_bytes=res_peak_rss,
        )
        f_rsha, f_rrel, _ = write_detached_receipt(rokb_dir, fail_rec)
        prior_attempts.append({
            "attempt-id": att_id,
            "timestamp": finished_iso,
            "mode": "run",
            "verdict": "error",
            "tier": "execute",
            "runner-version": RUNNER_VERSION,
            "exit-code": int(proc.returncode),
            "receipt-sha256": f_rsha,
            "receipt-path": f_rrel,
            "outputs-checked": [],
            "notes": (proc.stderr or "")[-500:].strip() or exec_err_msg,
            **({"resource-usage": resource_usage} if resource_usage else {}),
        })
        rr_fm.update({
            "modified": finished_iso,
            "run-at": finished_iso,
            "method": resolved_method_id,
            "experiment": experiment_id,
            "command": cmd_str,
            "provenance-mode": provenance_mode,
            "provenance-engine": prov_engine,
            "status": "failed",
            "inputs": input_pins,
            "outputs": rr_fm.get("outputs") or failed_output_pins,
            "replay-verdict": {
                "verdict": "error",
                "tier": "execute",
                "runner-version": RUNNER_VERSION,
                "environment": {
                    "container-digest": container_digest,
                    "resolved-via": resolved_via,
                    "provenance-engine": prov_engine,
                    "datalad-run-commit": None,
                    "pinned": container_digest is not None,
                    "standards-bypassed": False,
                },
                "outputs-checked": [],
                "numeric-checks": [],
                "structural-checks": [],
                "exit-code": int(proc.returncode),
                "notes": (proc.stderr or "")[-500:].strip() or exec_err_msg,
            },
            "attempts": prior_attempts,
            "provenance-hash": compute_body_hash(rr_body),
        })
        for key, value in (("workflow-script", script_rel), ("workflow-definition-sha", script_sha_hex),
                           ("code-commit", code_commit), ("container-image", container_name),
                           ("container-digest", container_digest), ("sif-sha256", container_digest)):
            if value:
                rr_fm[key] = value
            else:
                rr_fm.pop(key, None)
        _write_md_sidecar(rr_path, rr_fm, rr_body)
        sync_rokb(rokb_dir, check=False)
        raise RuntimeError(exec_err_msg)

    # Detect produced or refreshed output files
    produced_files: list[Path] = []
    seen_out_files: set[Path] = set()
    for p in explicit_out_paths:
        if not p.is_file():
            raise FileNotFoundError(f"Declared --output file was not created: {p}")
        if p not in seen_out_files:
            seen_out_files.add(p)
            produced_files.append(p)

    for p in cli_out_candidates:
        if p.is_file() and p not in seen_out_files:
            old_sig = before_declared.get(p)
            st = p.stat()
            if old_sig is None or (st.st_mtime_ns, st.st_size) != old_sig:
                seen_out_files.add(p)
                produced_files.append(p)

    after_tree = _snapshot_output_tree(workdir, rokb_dir)
    for p, sig in sorted(after_tree.items()):
        if p in seen_out_files:
            continue
        if p not in before_tree or before_tree[p] != sig:
            seen_out_files.add(p)
            produced_files.append(p)

    input_resolved_set = {_locate(workdir / pin["path"]) for pin in input_pins if pin.get("path")}
    produced_files = [p for p in produced_files if p not in input_resolved_set]

    if not produced_files:
        raise ValueError(
            "Command exited 0, but no new or modified output files were detected. "
            "Write outputs under analysis/ or out/, or pass --output <path> explicitly."
        )

    # Create or update derivative nodes in place
    output_pins: list[dict] = []
    outputs_checked: list[dict] = []
    deriv_dir = rokb_dir / "derivatives"
    deriv_dir.mkdir(parents=True, exist_ok=True)
    default_tier = "normalized-content" if provenance_mode == "deterministic" else "numeric-tolerance"

    for out_p in produced_files:
        try:
            rel_out = out_p.relative_to(workdir).as_posix()
        except ValueError:
            rel_out = str(out_p)
        raw_h = sha256_file(out_p.resolve())
        tier = "normalized-content" if (provenance_mode == "deterministic" and out_p.suffix.lower() == ".json") else (
            "byte-identical" if provenance_mode == "deterministic" else default_tier
        )
        expected_h, norm_label = normalized_hash(out_p) if tier == "normalized-content" else (raw_h, "none")

        d_fm_exec_fields = {"execution-status": "ok", "exit-code": 0}
        deriv_id = by_rel_path.get(rel_out)
        if deriv_id and by_id[deriv_id][1].get("type") == "derivative":
            d_path, d_fm, d_body = by_id[deriv_id]
            d_fm["modified"] = now_iso
            d_fm["status"] = "active"
            d_fm["provenance-mode"] = provenance_mode
            d_fm["output-path"] = rel_out
            d_fm["output-hash"] = raw_h
            d_fm["produced-by"] = resolved_method_id
            d_fm["experiment"] = experiment_id
            d_fm.update(d_fm_exec_fields)
            d_fm["provenance-hash"] = compute_body_hash(d_body)
            _write_md_sidecar(d_path, d_fm, d_body)
        else:
            deriv_id = f"derivative-{_slug(out_p.stem)}"
            if deriv_id in by_id and by_id[deriv_id][1].get("output-path") != rel_out:
                deriv_id = f"derivative-{_slug(rel_out)}"
            d_path = deriv_dir / f"{deriv_id}.md"
            d_body = f"\n# {out_p.name}\n\nOutput artifact at `{rel_out}` produced by `{resolved_method_id}`.\n"
            d_fm = {
                "id": deriv_id,
                "type": "derivative",
                "name": out_p.name,
                "created": now_iso,
                "modified": now_iso,
                "status": "active",
                "provenance-mode": provenance_mode,
                "output-path": rel_out,
                "output-format": out_p.suffix.lstrip(".").lower() or "binary",
                "output-hash": raw_h,
                "produced-by": resolved_method_id,
                "experiment": experiment_id,
                **d_fm_exec_fields,
                "edges": [dict(e) for e in program_edges],
                "provenance-hash": compute_body_hash(d_body),
            }
            _write_md_sidecar(d_path, d_fm, d_body)
            by_id[deriv_id] = (d_path, d_fm, d_body)
            by_rel_path[rel_out] = deriv_id

        output_pins.append({
            "node": deriv_id,
            "output-path": rel_out,
            "tier": tier,
            "expected-hash": expected_h,
        })
        outputs_checked.append({
            "node": deriv_id,
            "output-path": rel_out,
            "produced-hash": expected_h,
            "raw-hash": raw_h,
            "normalization": norm_label,
            "tier": tier,
            "bytes": out_p.resolve().stat().st_size,
        })

    # Create or update run-record node in place (with append-only `attempts` receipt)
    exp_short = _slug(experiment_id.replace("experiment-", "").replace("exp-", ""))
    artifact_short = _slug(Path(script_rel).stem if script_rel else produced_files[0].stem)
    resolved_run_id = run_id or f"run-{exp_short}-{artifact_short}"
    rr_dir = rokb_dir / "run-records"
    rr_dir.mkdir(parents=True, exist_ok=True)

    cmd_str = shlex.join(command_argv)
    verdict_obj = {
        "verdict": "executed",
        "tier": "execute",
        "runner-version": RUNNER_VERSION,
        "environment": {
            "container-digest": container_digest,
            "resolved-via": resolved_via,
            "provenance-engine": prov_engine,
            "datalad-run-commit": datalad_run_commit,
            "pinned": container_digest is not None,
            "standards-bypassed": False,
        },
        "outputs-checked": outputs_checked,
        "numeric-checks": [],
        "structural-checks": [],
        "exit-code": 0,
        "notes": "",
    }

    if resolved_run_id in by_id and by_id[resolved_run_id][1].get("type") == "run-record":
        rr_path, rr_fm, rr_body = by_id[resolved_run_id]
        prior_attempts = list(rr_fm.get("attempts") or []) if isinstance(rr_fm.get("attempts"), list) else []
    else:
        rr_path = rr_dir / f"{resolved_run_id}.md"
        rr_fm = {
            "id": resolved_run_id,
            "type": "run-record",
            "name": run_name or f"Run {artifact_short} for {experiment_id}",
            "created": now_iso,
            "edges": [dict(e) for e in program_edges],
        }
        rr_body = (
            f"\n# {rr_fm['name']}\n\n"
            f"- **Experiment:** `[[{experiment_id}]]`\n"
            f"- **Method:** `[[{resolved_method_id}]]`\n"
            f"- **Command:** `{cmd_str}`\n"
        )
        prior_attempts = []

    code_commit = _git_head_sha(workdir) if script_path is not None else None
    att_id = f"attempt-{len(prior_attempts) + 1:03d}"
    def_sha = compute_definition_sha256(
        method_id=resolved_method_id,
        command_argv=list(command_argv),
        provenance_mode=provenance_mode,
        inputs=input_pins,
        container_image=container_name,
        sif_sha256=container_digest,
        workflow_definition_sha=script_sha_hex,
        code_commit=code_commit,
    )
    ok_rec = build_run_receipt(
        attempt_id=att_id,
        run_record_id=resolved_run_id,
        mode="run",
        verdict="executed",
        definition_sha256=def_sha,
        argv=list(command_argv),
        started_at=started_iso,
        finished_at=finished_iso,
        exit_code=0,
        code_commit=code_commit,
        entrypoint=script_rel,
        entrypoint_sha256=script_sha_hex,
        env_kind="datalad-sif" if container_digest else "host-unpinned",
        sif_sha256=container_digest,
        datalad_container_name=container_name,
        datalad_run_commit=datalad_run_commit,
        inputs=input_pins,
        outputs=outputs_checked,
        resources_collector=res_collector,
        wall_ms=res_wall_ms,
        peak_rss_bytes=res_peak_rss,
    )
    ok_rsha, ok_rrel, _ = write_detached_receipt(rokb_dir, ok_rec)

    prior_attempts.append({
        "attempt-id": att_id,
        "timestamp": finished_iso,
        "mode": "run",
        "verdict": "executed",
        "tier": "execute",
        "runner-version": RUNNER_VERSION,
        "exit-code": 0,
        "receipt-sha256": ok_rsha,
        "receipt-path": ok_rrel,
        "outputs-checked": outputs_checked,
        **({"resource-usage": resource_usage} if resource_usage else {}),
    })

    rr_fm["modified"] = finished_iso
    rr_fm["run-at"] = finished_iso
    rr_fm["method"] = resolved_method_id
    rr_fm["experiment"] = experiment_id
    rr_fm["command"] = cmd_str
    rr_fm["provenance-mode"] = provenance_mode
    rr_fm["provenance-engine"] = prov_engine
    # Describe only this run: drop anything an earlier attempt had and this one does not
    for key, value in (("workflow-script", script_rel), ("workflow-definition-sha", script_sha_hex),
                       ("code-commit", code_commit),
                       ("datalad-run-commit", datalad_run_commit),
                       ("container-image", container_name),
                       ("container-digest", container_digest),
                       ("sif-sha256", container_digest)):
        if value:
            rr_fm[key] = value
        else:
            rr_fm.pop(key, None)
    rr_fm["status"] = "executed"
    rr_fm["inputs"] = input_pins
    rr_fm["outputs"] = output_pins
    rr_fm["replay-verdict"] = verdict_obj
    rr_fm["attempts"] = prior_attempts
    rr_fm["provenance-hash"] = compute_body_hash(rr_body)
    _write_md_sidecar(rr_path, rr_fm, rr_body)

    # Advance canonical experiment node status in place (never minting duplicate v2 experiments)
    if exp_fm.get("status") in ("planned", "active"):
        exp_fm["status"] = "executed"
        exp_fm["modified"] = finished_iso
        exp_fm["provenance-hash"] = compute_body_hash(exp_body)
        _write_md_sidecar(exp_path, exp_fm, exp_body)

    sync_res = sync_rokb(rokb_dir, check=False)

    if manifest_path:
        v_obj = RunVerdict(
            node=resolved_run_id,
            mode="run",
            status="executed",
            provenance_mode=provenance_mode,
            tier="execute",
            verdict="executed",
            environment=verdict_obj["environment"],
            inputs=input_pins,
            outputs=outputs_checked,
            command=cmd_str,
            exit_code=0,
            resources=ok_rec["resources"],
            receipt_sha256=ok_rsha,
            receipt_path=ok_rrel,
        )
        write_manifest([v_obj], manifest_path)

    return {
        "rokb": str(rokb_dir),
        "run-record": resolved_run_id,
        "experiment": experiment_id,
        "method": resolved_method_id,
        "provenance-engine": prov_engine,
        "datalad-run-commit": datalad_run_commit,
        "receipt-sha256": ok_rsha,
        "receipt-path": ok_rrel,
        "inputs": input_pins,
        "outputs": output_pins,
        "attempts": len(prior_attempts),
        "sync-errors": sync_res["errors"],
        "sync-warnings": sync_res["warnings"],
    }


def _main_capture(raw_argv: list[str]) -> int:
    if "--" in raw_argv:
        split_idx = raw_argv.index("--")
        flag_argv = raw_argv[:split_idx]
        cmd_argv = raw_argv[split_idx + 1:]
    else:
        flag_argv = raw_argv
        cmd_argv = []

    ap = argparse.ArgumentParser(
        prog="glimmer run",
        description="Zero-YAML execution wrapper: run a command (native or DataLad-backed), compute SHA-256/annex pins, and emit/update run-record + derivative nodes.",
    )
    ap.add_argument("rokb", nargs="?", default=None, help="optional path to RO-KB (auto-detected if omitted)")
    ap.add_argument("--experiment", "-e", required=True, help="canonical experiment node ID")
    ap.add_argument("--method", "-m", default=None, help="method node ID (auto-detected or scaffolded if omitted)")
    ap.add_argument("--input", "-i", action="append", dest="inputs", help="input node ID, path, or node=path (repeatable)")
    ap.add_argument("--output", "-o", action="append", dest="outputs", help="output file path (repeatable; auto-detected under analysis/ or out/ if omitted)")
    ap.add_argument("--id", dest="run_id", default=None, help="explicit run-record node ID")
    ap.add_argument("--name", dest="run_name", default=None, help="human-readable run title")
    ap.add_argument("--provenance-mode", choices=["deterministic", "stochastic", "agent-inferred"], default="deterministic")
    ap.add_argument("--backend", choices=["auto", "native", "datalad"], default="auto", help="execution backend: auto (datalad when available in a .datalad repo), native, or datalad (fail closed)")
    ap.add_argument("--container-name", default=None, help="registered DataLad container, or <subdataset>/<name> (invokes `datalad containers-run`)")
    ap.add_argument("--duct", action="store_true", help="record time and memory with con/duct (native and DataLad runs)")
    ap.add_argument("--run-root", default=None, help="explicit project working directory")
    ap.add_argument("--manifest", default=None, help="optional provenance manifest JSON output path")
    ap.add_argument("--json", action="store_true", dest="as_json", help="emit JSON receipt")
    args = ap.parse_args(flag_argv)

    try:
        res = capture_command_run(
            Path(args.rokb) if args.rokb else None,
            experiment_id=args.experiment,
            command_argv=cmd_argv,
            method_id=args.method,
            input_specs=args.inputs,
            output_specs=args.outputs,
            run_id=args.run_id,
            run_name=args.run_name,
            provenance_mode=args.provenance_mode,
            explicit_run_root=args.run_root,
            manifest_path=args.manifest,
            backend=args.backend,
            container_name=args.container_name,
            duct=args.duct,
        )
    except (ValueError, LookupError, FileNotFoundError, RuntimeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    if args.as_json:
        print(json.dumps(res, indent=2))
    else:
        print(f"  ▶ {res['run-record']}: executed via {res['provenance-engine']} (attempt #{res['attempts']})")
        if res.get("datalad-run-commit"):
            print(f"    datalad:    commit {res['datalad-run-commit'][:12]}")
        print(f"    experiment: {res['experiment']} | method: {res['method']}")
        for o in res["outputs"]:
            print(f"    output:     {o['node']} -> {o['output-path']} ({o['expected-hash'][:19]}...)")
        print(f"    sync:       {len(res['sync-errors'])} error(s), {len(res['sync-warnings'])} warning(s)")
    return 1 if res["sync-errors"] else 0


# ─────────────────────────────────────────────────────────────────────────────
# CLI
# ─────────────────────────────────────────────────────────────────────────────
def main(argv=None):
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    if any(tok in ("--experiment", "-e") or tok.startswith("--experiment=") for tok in raw_argv):
        sys.exit(_main_capture(raw_argv))

    ap = argparse.ArgumentParser(description="Run / reproduce Glimmer run-record nodes.")
    ap.add_argument("rokb", help="path to a Glimmer RO-KB directory")
    ap.add_argument("node_id", help="run-record id, or 'all'")
    ap.add_argument("--mode", choices=["run", "reproduce"], default="run")
    ap.add_argument("--manifest", default=None, help="write the provenance manifest JSON here")
    ap.add_argument("--write-verdict", action="store_true", help="write gate + verdict back into sidecars")
    ap.add_argument("--offline", action="store_true", help="do not datalad-get; treat missing inputs as unavailable")
    ap.add_argument("--no-container", action="store_true", help="run on the host instead of the pinned container")
    ap.add_argument("--no-gate", action="store_true", help="skip the standards gate (flagged dirty)")
    ap.add_argument("--run-root", help="explicit working directory (default: parent of rokb/, otherwise index directory)")
    args = ap.parse_args(raw_argv)

    rokb = Path(args.rokb)
    try:
        graph = load_graph(rokb)
    except (OSError, ValueError, KeyError) as exc:
        ap.error(str(exc))
    if args.node_id == "all":
        targets = [nid for nid, (_, fm) in graph.items() if fm.get("type") == "run-record"]
    else:
        targets = [t.strip() for t in args.node_id.split(",") if t.strip()]
    targets = list(dict.fromkeys(targets))
    try:
        targets = order_runs(graph, [t for t in targets if t in graph]) + [t for t in targets if t not in graph]
    except ValueError as exc:
        ap.error(str(exc))

    verdicts = []
    for nid in targets:
        v = run_node(rokb, nid, mode=args.mode, offline=args.offline,
                     no_container=args.no_container, no_gate=args.no_gate, graph=graph, run_root=args.run_root)
        verdicts.append(v)
        mark = {"executed": "▶", "verified": "✓", "reproduced-within-tolerance": "≈",
                "structurally-valid": "≋", "normalized-match": "≈", "checks-passed": "✓"}.get(v.verdict, "✗")
        print(f"  {mark} {nid}: {v.verdict}" + (f" [{v.tier}]" if v.tier else "")
              + (f" — {v.notes}" if v.notes else ""))
        if args.write_verdict and nid in graph:
            write_verdict_back(rokb, nid, v)
            graph = load_graph(rokb)  # refresh after writeback

    if args.manifest:
        m = write_manifest(verdicts, args.manifest)
        print(f"\nManifest: {args.manifest}  {json.dumps(m['summary'])}")

    bad = [v for v in verdicts if v.verdict not in SUCCESS]
    sys.exit(1 if bad or not verdicts else 0)


if __name__ == "__main__":
    main()
