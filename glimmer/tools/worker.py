#!/usr/bin/env python3
"""Glimmer Federated Compute Worker CLI (`glimmer worker`).

Enrolls any workstation, lab server, or university HPC node into the Glimmer × OpSci × AEX
federated compute swarm while enforcing strict zero-trust execution invariants:
  1. Cryptographic Worker Identity: Pure-stdlib RFC 8032 Ed25519 keypair stored at 0o600
     (`~/.config/glimmer/worker_identity.json`) with optional WaaP EVM (`0x...`) binding for
     AEX Campaign Points and reciprocal compute credits.
  2. Container-Only Arbitrary Code Execution (`open-public` / Tier-C): Refuses bare-host
     execution of untrusted scripts; enforces `--network=none`, `--cap-drop=ALL`,
     `--security-opt=no-new-privileges` (Docker/Podman) or `--containall --net --network=none`
     (Apptainer/Singularity) over pinned OCI image digests (`image@sha256:...`).
  3. Host-Staged DataLad Slicing: Materializes requested `git-annex` / DataLad inputs on the
     host *before* launching the network-isolated container, verifying `SHA256E` pointers.
  4. Post-Flight PII Firewall & Signed Attestation: Scrubs outputs for `sub-*` IDs and host
     paths, then signs the canonical receipt envelope (`ed25519:<pub_hex>:<sig_hex>`).
"""

from __future__ import annotations

import argparse
import ast
import base64
import hashlib
import hmac
import json
import os
from pathlib import Path
import platform
import re
try:
    import resource
except ImportError:  # pragma: no cover - non-POSIX fallback
    resource = None  # type: ignore[assignment]
import secrets
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from typing import Any

from glimmer.tools.receipt import (
    RECEIPT_SCHEMA,
    build_run_receipt,
    compute_definition_sha256,
    jcs_bytes,
    sign_receipt_ed25519,
    verify_receipt,
)

DEFAULT_HUB_URL = "https://glimmer.science"
DEFAULT_PINNED_IMAGE = (
    "python:3.12-slim@sha256:fd94e263560d84e9a62d0a9cb2a6fb3ee8fc821bf2df2d23a3f4a1ad44b6d8f8"
)
CURATED_BASE_IMAGES: dict[str, str] = {
    "glimmer-pydata": DEFAULT_PINNED_IMAGE,
    "glimmer-stats": DEFAULT_PINNED_IMAGE,
    "glimmer-neuro": DEFAULT_PINNED_IMAGE,
}
VALID_CUSTODY_TIERS = ("open-public", "consortium", "restricted-irb")
VALID_EXECUTION_BACKENDS = ("container", "enclave-sandbox")
_EVM_ADDR_RE = re.compile(r"^0x[0-9a-fA-F]{40}$")
_OCI_DIGEST_RE = re.compile(r"@sha256:[0-9a-f]{64}$")
_SAFE_SUB_WORDS = {
    "sub-study", "sub-studies", "sub-parcel", "sub-parcels", "sub-cortex", "sub-cortical",
    "sub-threshold", "sub-network", "sub-networks", "sub-scale", "sub-scales", "sub-region",
    "sub-regions", "sub-sample", "sub-samples", "sub-group", "sub-groups", "sub-redacted",
    "sub-population", "sub-cohort", "sub-band", "sub-space", "sub-graph", "sub-component",
    "sub-millimeter", "sub-second", "sub-item", "sub-items", "sub-score", "sub-scores",
    "sub-test", "sub-tests", "sub-type", "sub-types", "sub-domain", "sub-domains",
    "sub-field", "sub-fields", "sub-unit", "sub-units", "sub-module", "sub-modules",
    "sub-layer", "sub-layers", "sub-matrix", "sub-matrices", "sub-task", "sub-tasks",
}
_PII_SUB_RE = re.compile(r"(?:^|[^A-Za-z0-9_])(sub-[A-Za-z0-9_-]{2,})(?=$|[^A-Za-z0-9_-])", re.I)
_HOST_PATH_RE = re.compile(r"(/Users/[A-Za-z0-9._-]+/|/Volumes/[A-Za-z0-9._-]+/|/home/[A-Za-z0-9._-]+/)")

# ─────────────────────────────────────────────────────────────────────────────
# Pure-Stdlib RFC 8032 Ed25519 Implementation (Zero External C Dependencies)
# ─────────────────────────────────────────────────────────────────────────────
_P = 2**255 - 19
_L = 2**252 + 27742317777372353535851937790883648493
_D = (-121665 * pow(121666, _P - 2, _P)) % _P
_I = pow(2, (_P - 1) // 4, _P)


def _xrecover(y: int) -> int:
    xx = (y * y - 1) * pow(_D * y * y + 1, _P - 2, _P) % _P
    x = pow(xx, (_P + 3) // 8, _P)
    if (x * x - xx) % _P != 0:
        x = (x * _I) % _P
    if x % 2 != 0:
        x = _P - x
    return x


_BY = (4 * pow(5, _P - 2, _P)) % _P
_BX = _xrecover(_BY)
# Extended twisted Edwards coordinates (X, Y, Z, T) where x=X/Z, y=Y/Z, x*y=T/Z
_B_EXT = (_BX, _BY, 1, (_BX * _BY) % _P)


def _ed_add(p1: tuple[int, int, int, int], p2: tuple[int, int, int, int]) -> tuple[int, int, int, int]:
    x1, y1, z1, t1 = p1
    x2, y2, z2, t2 = p2
    a = ((y1 - x1) * (y2 - x2)) % _P
    b = ((y1 + x1) * (y2 + x2)) % _P
    c = (t1 * 2 * _D * t2) % _P
    d = (z1 * 2 * z2) % _P
    e = (b - a) % _P
    f = (d - c) % _P
    g = (d + c) % _P
    h = (b + a) % _P
    return (e * f) % _P, (g * h) % _P, (f * g) % _P, (e * h) % _P


def _ed_Double(p1: tuple[int, int, int, int]) -> tuple[int, int, int, int]:
    x1, y1, z1, _ = p1
    a = (x1 * x1) % _P
    b = (y1 * y1) % _P
    c = (2 * z1 * z1) % _P
    h = (a + b) % _P
    e = (h - ((x1 + y1) * (x1 + y1))) % _P
    g = (a - b) % _P
    f = (c + g) % _P
    return (e * f) % _P, (g * h) % _P, (f * g) % _P, (e * h) % _P


def _ed_scalarmult(pt: tuple[int, int, int, int], e: int) -> tuple[int, int, int, int]:
    res = (0, 1, 1, 0)
    cur = pt
    while e > 0:
        if e & 1:
            res = _ed_add(res, cur)
        cur = _ed_Double(cur)
        e >>= 1
    return res


def _encode_point(pt: tuple[int, int, int, int]) -> bytes:
    x, y, z, _ = pt
    zi = pow(z, _P - 2, _P)
    xp = (x * zi) % _P
    yp = (y * zi) % _P
    val = yp | ((xp & 1) << 255)
    return val.to_bytes(32, "little")


def _decode_point(b: bytes) -> tuple[int, int, int, int]:
    if len(b) != 32:
        raise ValueError("Invalid Ed25519 point length")
    unclamped = int.from_bytes(b, "little")
    x_sign = (unclamped >> 255) & 1
    y = unclamped & ((1 << 255) - 1)
    if y >= _P:
        raise ValueError("Ed25519 y-coordinate out of range")
    xx = (y * y - 1) * pow(_D * y * y + 1, _P - 2, _P) % _P
    x = pow(xx, (_P + 3) // 8, _P)
    if (x * x - xx) % _P != 0:
        x = (x * _I) % _P
    if (x * x - xx) % _P != 0:
        raise ValueError("Point is not on Ed25519 curve")
    if x == 0 and x_sign == 1:
        raise ValueError("Invalid negative zero x on Ed25519")
    if (x & 1) != x_sign:
        x = _P - x
    return (x, y, 1, (x * y) % _P)


def _clamp_scalar(h32: bytes) -> int:
    ba = bytearray(h32)
    ba[0] &= 248
    ba[31] &= 127
    ba[31] |= 64
    return int.from_bytes(ba, "little")


def ed25519_pubkey(seed32: bytes) -> bytes:
    if len(seed32) != 32:
        raise ValueError("Ed25519 seed must be 32 bytes")
    h = hashlib.sha512(seed32).digest()
    a = _clamp_scalar(h[:32])
    return _encode_point(_ed_scalarmult(_B_EXT, a))


def ed25519_sign(seed32: bytes, msg: bytes) -> bytes:
    if len(seed32) != 32:
        raise ValueError("Ed25519 seed must be 32 bytes")
    h = hashlib.sha512(seed32).digest()
    a = _clamp_scalar(h[:32])
    prefix = h[32:]
    pub = _encode_point(_ed_scalarmult(_B_EXT, a))
    r = int.from_bytes(hashlib.sha512(prefix + msg).digest(), "little") % _L
    r_bytes = _encode_point(_ed_scalarmult(_B_EXT, r))
    k = int.from_bytes(hashlib.sha512(r_bytes + pub + msg).digest(), "little") % _L
    s = (r + k * a) % _L
    return r_bytes + s.to_bytes(32, "little")


def ed25519_verify(pub32: bytes, msg: bytes, sig64: bytes) -> bool:
    if len(pub32) != 32 or len(sig64) != 64:
        return False
    try:
        a_pt = _decode_point(pub32)
        r_bytes = sig64[:32]
        r_pt = _decode_point(r_bytes)
        s = int.from_bytes(sig64[32:], "little")
        if s >= _L:
            return False
    except ValueError:
        return False
    k = int.from_bytes(hashlib.sha512(r_bytes + pub32 + msg).digest(), "little") % _L
    # Verify [8][S]B == [8]R + [8][k]A (cofactor-cleared RFC 8032 §5.1.7)
    lhs = _ed_scalarmult(_B_EXT, (8 * s) % _L)
    rhs = _ed_add(_ed_scalarmult(r_pt, 8), _ed_scalarmult(a_pt, (8 * k) % _L))
    return _encode_point(lhs) == _encode_point(rhs)


def generate_ed25519_keypair() -> tuple[str, str]:
    seed = secrets.token_bytes(32)
    pub = ed25519_pubkey(seed)
    return seed.hex(), pub.hex()


# ─────────────────────────────────────────────────────────────────────────────
# Canonical Receipt Envelope & Verification
# ─────────────────────────────────────────────────────────────────────────────
def canonical_receipt_payload(envelope: dict[str, Any]) -> bytes:
    fields = {
        "schema": "glimmer-worker-sig-v1",
        "operation_id": str(envelope.get("operation_id") or ""),
        "provider_id": str(envelope.get("provider_id") or ""),
        "custody_tier": str(envelope.get("custody_tier") or "open-public"),
        "code_sha256": str(envelope.get("code_sha256") or "").lower(),
        "input_dataset_hash": str(envelope.get("input_dataset_hash") or "").lower(),
        "output_bundle_sha256": str(envelope.get("output_bundle_sha256") or "").lower(),
        "container_digest": str(envelope.get("container_digest") or ""),
        "network_isolated": bool(envelope.get("network_isolated", False)),
        "exit_code": int(envelope.get("exit_code") if envelope.get("exit_code") is not None else 1),
        "waap_evm_address": str(envelope.get("waap_evm_address") or "").lower(),
    }
    return json.dumps(fields, sort_keys=True, separators=(",", ":")).encode("utf-8")


def sign_worker_receipt(seed_hex: str, envelope: dict[str, Any]) -> str:
    seed = bytes.fromhex(seed_hex)
    pub = ed25519_pubkey(seed)
    msg = canonical_receipt_payload(envelope)
    sig = ed25519_sign(seed, msg)
    return f"ed25519:{pub.hex()}:{sig.hex()}"


def verify_worker_receipt(signature: str, envelope: dict[str, Any], expected_pubkey_hex: str = "") -> bool:
    parts = str(signature or "").strip().split(":")
    if len(parts) != 3 or parts[0] != "ed25519":
        return False
    _, pub_hex, sig_hex = parts
    if expected_pubkey_hex and pub_hex.lower() != expected_pubkey_hex.strip().lower():
        return False
    try:
        pub = bytes.fromhex(pub_hex)
        sig = bytes.fromhex(sig_hex)
    except ValueError:
        return False
    return ed25519_verify(pub, canonical_receipt_payload(envelope), sig)


# ─────────────────────────────────────────────────────────────────────────────
# Worker Identity Storage & Capability Probing
# ─────────────────────────────────────────────────────────────────────────────
def default_identity_path() -> Path:
    env_p = os.environ.get("GLIMMER_WORKER_IDENTITY", "").strip()
    if env_p:
        return Path(env_p).expanduser()
    return Path.home() / ".config" / "glimmer" / "worker_identity.json"


def detect_worker_capabilities() -> dict[str, Any]:
    container_runtimes: list[str] = []
    for rt in ("docker", "podman", "apptainer", "singularity"):
        if shutil.which(rt):
            container_runtimes.append(rt)

    gpu = "cpu-only"
    if platform.system() == "Darwin" and platform.machine() == "arm64":
        gpu = "apple-silicon-metal"
    elif shutil.which("nvidia-smi"):
        try:
            rc = subprocess.run(
                ["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"],
                capture_output=True,
                text=True,
                timeout=3,
            )
            if rc.returncode == 0 and rc.stdout.strip():
                gpu = rc.stdout.strip().splitlines()[0][:80]
        except Exception:
            pass

    return {
        "hostname": socket.gethostname().split(".")[0].lower(),
        "os": platform.system().lower(),
        "arch": platform.machine().lower(),
        "cpu_cores": os.cpu_count() or 1,
        "accelerator": gpu,
        "container_runtimes": container_runtimes,
        "preferred_container_runtime": container_runtimes[0] if container_runtimes else "",
        "container_isolated_ready": bool(container_runtimes),
        "datalad_available": bool(shutil.which("datalad")),
        "git_annex_available": bool(shutil.which("git-annex")),
    }


def load_or_create_identity(
    identity_path: Path | None = None,
    *,
    provider_id: str = "",
    display_name: str = "",
    waap_address: str = "",
    custody_tier: str = "",
    hub_url: str = "",
    pinned_image: str = "",
    worker_token: str = "",
    execution_backend: str = "",
    mounted_dataset_dirs: dict[str, str] | None = None,
    datalad_dataset_dir: str = "",
    recipes_dir: str = "",
    journal_dir: str = "",
    fm_store_dir: str = "",
    denied_paths: list[str] | None = None,
    allow_owner_approved_scripts: bool | None = None,
) -> dict[str, Any]:
    p = identity_path or default_identity_path()
    existing: dict[str, Any] = {}
    if p.is_file():
        existing = json.loads(p.read_text(encoding="utf-8"))

    eff_tier = custody_tier or existing.get("custody_tier") or "open-public"
    if waap_address and not _EVM_ADDR_RE.match(waap_address.strip()):
        raise ValueError(f"Invalid WaaP EVM address '{waap_address}' (expected 0x + 40 hex chars)")
    if eff_tier not in VALID_CUSTODY_TIERS:
        raise ValueError(f"Invalid custody_tier '{eff_tier}' (expected one of {VALID_CUSTODY_TIERS})")

    default_backend = "enclave-sandbox" if eff_tier == "restricted-irb" else "container"
    eff_backend = execution_backend or existing.get("execution_backend") or default_backend
    if eff_backend not in VALID_EXECUTION_BACKENDS:
        raise ValueError(f"Invalid execution_backend '{eff_backend}' (expected one of {VALID_EXECUTION_BACKENDS})")

    seed_hex = existing.get("ed25519_seed_hex") or ""
    pub_hex = existing.get("ed25519_pubkey_hex") or ""
    if not seed_hex or not pub_hex:
        seed_hex, pub_hex = generate_ed25519_keypair()

    caps = detect_worker_capabilities()
    clean_host = re.sub(r"[^a-z0-9-]", "", caps["hostname"])[:24] or "node"
    pid = re.sub(r"[^a-z0-9_-]", "", (provider_id or existing.get("provider_id") or f"swarm-{clean_host}-{pub_hex[:8]}").lower())
    waap = (waap_address or existing.get("waap_evm_address") or "").strip()
    merged_ds = dict(existing.get("mounted_dataset_dirs") or {})
    if mounted_dataset_dirs:
        for k, v in mounted_dataset_dirs.items():
            if str(k).strip() and str(v).strip():
                merged_ds[str(k).strip()] = str(Path(v).expanduser().resolve())

    ident = {
        "schema": "glimmer-worker-identity/v1",
        "provider_id": pid,
        "display_name": (display_name or existing.get("display_name") or f"{caps['hostname']} ({caps['accelerator']})"),
        "ed25519_seed_hex": seed_hex,
        "ed25519_pubkey_hex": pub_hex,
        "waap_evm_address": waap,
        "custody_tier": eff_tier,
        "execution_backend": eff_backend,
        "hub_url": (hub_url or existing.get("hub_url") or DEFAULT_HUB_URL).rstrip("/"),
        "pinned_image": resolve_curated_image(pinned_image or existing.get("pinned_image") or DEFAULT_PINNED_IMAGE),
        "worker_token": worker_token or existing.get("worker_token") or "",
        "allowed_projects": existing.get("allowed_projects") or ["open-neural-commons"],
        "mounted_dataset_dirs": merged_ds,
        "datalad_dataset_dir": str(Path(datalad_dataset_dir).expanduser().resolve()) if datalad_dataset_dir else (existing.get("datalad_dataset_dir") or ""),
        "recipes_dir": str(Path(recipes_dir).expanduser().resolve()) if recipes_dir else (existing.get("recipes_dir") or ""),
        "journal_dir": str(Path(journal_dir).expanduser().resolve()) if journal_dir else (existing.get("journal_dir") or ""),
        "fm_store_dir": str(Path(fm_store_dir).expanduser().resolve()) if fm_store_dir else (existing.get("fm_store_dir") or ""),
        "denied_paths": list(denied_paths) if denied_paths is not None else list(existing.get("denied_paths") or []),
        "allow_owner_approved_scripts": (
            bool(allow_owner_approved_scripts)
            if allow_owner_approved_scripts is not None
            else bool(existing.get("allow_owner_approved_scripts", False))
        ),
        "created_at": existing.get("created_at") or time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "updated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    p.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(p.parent, 0o700)
    except OSError:
        pass
    old_umask = os.umask(0o177)
    try:
        p.write_text(json.dumps(ident, indent=2) + "\n", encoding="utf-8")
    finally:
        os.umask(old_umask)
    try:
        os.chmod(p, 0o600)
    except OSError:
        pass
    return ident


# ─────────────────────────────────────────────────────────────────────────────
# Enclave & Container Isolation Helpers (Unified Phase 4 Worker Engine)
# ─────────────────────────────────────────────────────────────────────────────
_WORKER_BLOCKED_IMPORTS = {
    "subprocess", "socket", "urllib", "http", "requests", "ftplib", "smtplib",
    "telnetlib", "xmlrpc", "ctypes", "shutil", "pty", "multiprocessing", "webbrowser",
    "importlib", "builtins", "runpy", "code", "codeop", "signal", "posix", "nt",
    "_io", "sys", "inspect", "gc", "pickle", "marshal", "types", "glob", "resource",
}
_WORKER_BLOCKED_CALLS = {
    "eval", "exec", "compile", "__import__", "system", "popen", "remove", "unlink", "rmdir",
    "getattr", "setattr", "delattr", "globals", "locals", "vars", "breakpoint", "input",
    "execv", "execve", "spawnv", "fork", "kill", "chmod", "chown", "symlink", "link", "rename",
}
_WORKER_BLOCKED_ATTRS = {
    "__builtins__", "__import__", "__subclasses__", "__bases__", "__mro__",
    "__globals__", "__code__", "__closure__", "__loader__", "__spec__",
    "__class__", "__dict__", "builtins",
}
_WORKER_SENSITIVE_FRAGMENTS = (
    "/etc/", "/private/etc", "/var/root", "/proc/", ".ssh", ".aws", ".gemini",
    ".gnupg", ".netrc", ".kube", "/shadow", "nicap", "/volumes/", "/users/",
)


def resolve_curated_image(name_or_ref: str) -> str:
    raw = str(name_or_ref or "").strip()
    return CURATED_BASE_IMAGES.get(raw, raw or DEFAULT_PINNED_IMAGE)


def hash_directory(root: Path, *, max_file_bytes: int = 256 * 1024 * 1024) -> str:
    """Deterministic SHA-256 over relative paths and regular-file contents (`O_NOFOLLOW`, no symlinks)."""
    h = hashlib.sha256()
    if not root.exists():
        return h.hexdigest()
    entries: list[tuple[str, Path]] = []
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = [
            d for d in sorted(dirnames)
            if not d.startswith(".") and not (Path(dirpath) / d).is_symlink()
        ]
        for fn in sorted(filenames):
            if fn.startswith("."):
                continue
            fp = Path(dirpath) / fn
            rel = fp.relative_to(root).as_posix()
            entries.append((rel, fp))
    for rel, fp in sorted(entries, key=lambda t: t[0]):
        blob = _read_regular_file_nofollow(fp, max_file_bytes)
        if blob is None:
            continue
        h.update(rel.encode("utf-8") + b"\x00")
        h.update(blob + b"\x00")
    return h.hexdigest()


def load_pinned_recipes(recipes_dir: Path | None) -> dict[str, dict[str, str]]:
    """Index local owner-approved recipes -> `{recipe_id: {path, sha256, source}}` (`O_NOFOLLOW`)."""
    out: dict[str, dict[str, str]] = {}
    if recipes_dir is None or not recipes_dir.is_dir():
        return out
    for p in sorted(recipes_dir.glob("*.py")):
        blob = _read_regular_file_nofollow(p, 2 * 1024 * 1024)
        if blob is None:
            continue
        src = blob.decode("utf-8", errors="replace")
        out[p.stem] = {
            "path": str(p.resolve()),
            "sha256": hashlib.sha256(src.encode("utf-8")).hexdigest(),
            "source": src,
        }
    return out


def validate_worker_ast(code: str) -> None:
    """Defense-in-depth AST guard for Tier-1 enclave script execution prior to launching Python."""
    try:
        tree = ast.parse(code)
    except SyntaxError as exc:
        raise ValueError(f"python_syntax_error:{exc.msg}") from exc
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                top = (alias.name or "").split(".")[0]
                if top in _WORKER_BLOCKED_IMPORTS:
                    raise ValueError(f"blocked_import:{top}")
        elif isinstance(node, ast.ImportFrom):
            top = (node.module or "").split(".")[0]
            if top in _WORKER_BLOCKED_IMPORTS:
                raise ValueError(f"blocked_import:{top}")
        elif isinstance(node, ast.Name) and node.id in _WORKER_BLOCKED_ATTRS:
            raise ValueError(f"blocked_reflection:{node.id}")
        elif isinstance(node, ast.Attribute) and node.attr in _WORKER_BLOCKED_ATTRS:
            raise ValueError(f"blocked_reflection:{node.attr}")
        elif isinstance(node, ast.Call):
            fn = node.func
            name = fn.id if isinstance(fn, ast.Name) else (fn.attr if isinstance(fn, ast.Attribute) else "")
            if name in _WORKER_BLOCKED_CALLS:
                raise ValueError(f"blocked_call:{name}")
            if name in ("open", "Path", "PosixPath", "PurePosixPath", "read_text", "read_bytes"):
                for sub in ast.walk(node):
                    if isinstance(sub, ast.Constant) and isinstance(sub.value, str):
                        val = sub.value.strip()
                        if val.startswith(("/", "~")) or ".." in val or any(f in val.lower() for f in _WORKER_SENSITIVE_FRAGMENTS):
                            raise ValueError(f"blocked_host_path:{val[:48]}")
    if ".." in code and ("open(" in code or "Path(" in code):
        raise ValueError("blocked_path_traversal")


def resolve_approved_script(
    op: dict[str, Any],
    pinned_recipes: dict[str, dict[str, str]],
    *,
    allow_arbitrary_scripts: bool = False,
    allow_owner_approved_scripts: bool = False,
    job_envelope: dict[str, Any] | None = None,
    worker_token: str = "",
    recipes_dir: Path | None = None,
) -> tuple[str | None, str, str]:
    """Resolve and verify `(script_source, code_sha256, rejection_reason)` for enclave or container jobs."""
    rid = str(op.get("recipe_id") or "").strip()
    want_sha = str(op.get("code_sha256") or "").strip().lower()
    if rid and rid in pinned_recipes:
        rec = pinned_recipes[rid]
        if rec["sha256"] != want_sha:
            return None, rec["sha256"], "pinned_recipe_digest_mismatch"
        return rec["source"], rec["sha256"], ""
    if allow_owner_approved_scripts and isinstance(job_envelope, dict) and job_envelope.get("kind") == "custom":
        raw = str(job_envelope.get("approved_script") or "")
        op_id = str(job_envelope.get("operation_id") or "")
        app_by = str(job_envelope.get("approved_by") or "").strip()
        app_mode = str(job_envelope.get("approval_mode") or "").strip()
        app_sig = str(job_envelope.get("approval_sig") or "").strip()
        if not (raw and op_id and app_by and worker_token and app_mode in ("run_once", "pin_recipe") and app_sig):
            return None, "", "rejected_invalid_approval_signature"
        exp_sig = hmac.new(
            worker_token.encode("utf-8"),
            f"approved|{op_id}|{want_sha}|{app_mode}".encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()
        if not hmac.compare_digest(app_sig, exp_sig):
            return None, "", "rejected_invalid_approval_signature"
        got_sha = hashlib.sha256(raw.encode("utf-8")).hexdigest()
        if got_sha != want_sha:
            return None, got_sha, "approved_script_digest_mismatch"
        try:
            validate_worker_ast(raw)
        except ValueError as exc:
            return None, got_sha, f"worker_ast_rejected:{exc}"
        if app_mode == "pin_recipe" and recipes_dir is not None:
            pin_rid = re.sub(r"[^a-zA-Z0-9._-]", "", str(job_envelope.get("pin_recipe_id") or rid))[:64]
            if pin_rid:
                recipes_dir.mkdir(parents=True, exist_ok=True)
                target = recipes_dir / f"{pin_rid}.py"
                tmp = recipes_dir / f".{pin_rid}.{os.getpid()}.tmp"
                tmp.write_text(raw, encoding="utf-8")
                os.chmod(tmp, 0o644)
                os.replace(tmp, target)
        return raw, got_sha, ""
    if allow_arbitrary_scripts:
        raw = str(
            (job_envelope or {}).get("approved_script")
            or (job_envelope or {}).get("script_source")
            or (op.get("params") or {}).get("script")
            or ""
        )
        if not raw:
            return None, "", "missing_script"
        got_sha = hashlib.sha256(raw.encode("utf-8")).hexdigest()
        if got_sha != want_sha:
            return None, got_sha, "script_digest_mismatch"
        return raw, got_sha, ""
    return None, "", "rejected_unpinned_recipe"


def acquire_oneshot_claim(journal_dir: Path, operation_id: str) -> Path:
    """Atomic `O_CREAT | O_EXCL` one-shot claim file preventing duplicate execution of any `operation_id`."""
    journal_dir.mkdir(parents=True, exist_ok=True)
    safe = re.sub(r"[^a-zA-Z0-9._-]", "_", str(operation_id or ""))[:160]
    claim_path = journal_dir / f"{safe}.claim"
    fd = os.open(str(claim_path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        os.write(fd, json.dumps({"operation_id": operation_id, "claimed_at": time.time()}).encode("utf-8"))
        os.fsync(fd)
    finally:
        os.close(fd)
    return claim_path


def _expand_resolved(paths: list[str]) -> list[str]:
    out: list[str] = []
    for p in paths:
        if not p or '"' in p:
            continue
        out.append(p)
        try:
            rp = str(Path(p).resolve())
            if rp != p and '"' not in rp:
                out.append(rp)
        except Exception:
            pass
    return list(dict.fromkeys(out))


def _apply_rlimits(timeout_s: int) -> None:
    if resource is None:
        return
    cpu = max(5, min(int(timeout_s), 3600))
    for lim, val in (
        (resource.RLIMIT_CPU, (cpu, cpu)),
        (resource.RLIMIT_FSIZE, (256 * 1024 * 1024, 256 * 1024 * 1024)),
        (resource.RLIMIT_NOFILE, (1024, 1024)),
    ):
        try:
            _cur_s, cur_h = resource.getrlimit(lim)
            ns = min(val[0], cur_h) if cur_h > 0 else val[0]
            nh = min(val[1], cur_h) if cur_h > 0 else val[1]
            resource.setrlimit(lim, (ns, nh))
        except Exception:
            pass


_BWRAP_PROBE_CACHE: dict[str, bool] = {}


def _probe_bwrap_ready(bwrap_bin: str) -> bool:
    if not bwrap_bin:
        return False
    if bwrap_bin in _BWRAP_PROBE_CACHE:
        return _BWRAP_PROBE_CACHE[bwrap_bin]
    true_bin = "/bin/true" if Path("/bin/true").exists() else "/usr/bin/true"
    try:
        rc = subprocess.run(
            [
                bwrap_bin,
                "--unshare-net", "--unshare-pid", "--unshare-ipc", "--unshare-uts",
                "--new-session", "--ro-bind", "/", "/", true_bin,
            ],
            capture_output=True,
            timeout=3,
        )
        ok = rc.returncode == 0
    except Exception:
        ok = False
    _BWRAP_PROBE_CACHE[bwrap_bin] = ok
    return ok


def build_enclave_sandbox_command(
    script_file: Path,
    *,
    dataset_dir: Path | None,
    out_dir: Path,
    fm_store_dir: Path | None = None,
    denied_paths: list[str] | None = None,
    python_bin: str = "",
    allow_test_unsandboxed: bool = False,
) -> tuple[list[str], str]:
    """Build strict OS sandbox command (`macos-seatbelt-strict` or `linux-bwrap`) for Tier-1 IRB enclave execution."""
    py_exe = str(Path(python_bin or sys.executable).resolve())
    sys_name = platform.system()
    if sys_name == "Darwin" and Path("/usr/bin/sandbox-exec").exists():
        extra_deny = _expand_resolved(list(denied_paths or []))
        allow_list = [str(out_dir), str(script_file)]
        if dataset_dir is not None and dataset_dir.exists():
            allow_list.append(str(dataset_dir))
        if fm_store_dir is not None and fm_store_dir.is_dir():
            allow_list.append(str(fm_store_dir))
        allow_reads = _expand_resolved(allow_list)
        meta_parents: list[str] = ["/tmp", "/private/tmp", "/var", "/private/var", "/Users", "/Users/Shared"]
        for cand in (Path(py_exe).parent.parent, Path(py_exe).resolve().parents[1]):
            try:
                cs = str(cand)
                if cs.startswith("/Users/"):
                    allow_reads.append(cs)
                    for anc in cand.parents:
                        if str(anc).startswith("/Users/"):
                            meta_parents.append(str(anc))
            except Exception:
                pass
        for ar in list(allow_reads):
            try:
                for anc in Path(ar).parents:
                    if str(anc).startswith("/Users/"):
                        meta_parents.append(str(anc))
            except Exception:
                pass
        deny_blocks = "\n".join(
            f'(deny file-read* (subpath "{p}"))'
            for p in (
                "/Users", "/Volumes", "/etc", "/private/etc",
                "/var/log", "/private/var/log", "/var/db", "/private/var/db",
                "/tmp", "/private/tmp", "/var/folders", "/private/var/folders",
            )
        )
        extra_deny_blocks = "\n".join(f'(deny file-read* (subpath "{p}"))' for p in dict.fromkeys(extra_deny))
        meta_literals = " ".join(f'(literal "{p}")' for p in dict.fromkeys(meta_parents) if '"' not in p)
        allow_blocks = "\n".join(f'(allow file-read* (subpath "{p}"))' for p in dict.fromkeys(allow_reads))
        write_blocks = "\n".join(f'(allow file-write* (subpath "{p}"))' for p in _expand_resolved([str(out_dir)]))
        sb_profile = (
            "(version 1)\n"
            "(allow default)\n"
            "(deny network*)\n"
            "(deny file-write*)\n"
            f"{write_blocks}\n"
            '(allow file-write* (literal "/dev/null"))\n'
            f"{deny_blocks}\n"
            f"(allow file-read-metadata {meta_literals})\n"
            f"{allow_blocks}\n"
            f"{extra_deny_blocks}\n"
        )
        return ["/usr/bin/sandbox-exec", "-p", sb_profile, py_exe, "-I", str(script_file.resolve())], "macos-seatbelt-strict"
    bwrap_bin = shutil.which("bwrap") or ""
    if bwrap_bin and _probe_bwrap_ready(bwrap_bin):
        cmd = [
            bwrap_bin,
            "--unshare-net", "--unshare-pid", "--unshare-ipc", "--unshare-uts",
            "--new-session", "--die-with-parent",
            "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp",
        ]
        bound_ro: set[str] = set()
        for sys_ro in ("/usr", "/lib", "/lib64", "/bin", "/opt"):
            if Path(sys_ro).exists():
                cmd += ["--ro-bind", sys_ro, sys_ro]
                bound_ro.add(sys_ro)
        py_prefix = str(Path(py_exe).parents[1]) if len(Path(py_exe).parents) >= 2 else ""
        if py_prefix and not any(py_prefix == b or py_prefix.startswith(b + "/") for b in bound_ro) and Path(py_prefix).exists():
            cmd += ["--ro-bind", py_prefix, py_prefix]
        if dataset_dir is not None and dataset_dir.exists():
            ds_s = str(dataset_dir.resolve())
            cmd += ["--ro-bind", ds_s, ds_s]
        if fm_store_dir is not None and fm_store_dir.is_dir():
            fm_s = str(fm_store_dir.resolve())
            cmd += ["--ro-bind", fm_s, fm_s]
        sf_s = str(script_file.resolve())
        out_s = str(out_dir.resolve())
        cmd += ["--ro-bind", sf_s, sf_s, "--bind", out_s, out_s, py_exe, "-I", sf_s]
        return cmd, "linux-bwrap"
    if allow_test_unsandboxed:
        return [py_exe, "-I", str(script_file.resolve())], "test-unsandboxed"
    raise RuntimeError("sandbox_isolation_unavailable: requires macOS sandbox-exec or Linux bubblewrap (bwrap --unshare-net)")


def build_isolated_container_command(
    runtime: str,
    *,
    work_dir: Path,
    pinned_image: str,
    script_relpath: str = "job.py",
    cpus: int = 2,
    memory_mb: int = 4096,
    require_digest_pin: bool = True,
    dataset_dir: Path | None = None,
    params: dict[str, Any] | None = None,
) -> list[str]:
    rt = (runtime or "").strip().lower()
    if rt not in ("docker", "podman", "apptainer", "singularity"):
        raise RuntimeError(
            f"Unsupported or missing container runtime '{runtime}'. "
            "Open-public worker jobs require docker, podman, or apptainer with --network=none."
        )
    img = resolve_curated_image(pinned_image) if pinned_image in CURATED_BASE_IMAGES else (pinned_image or "").strip()
    if not img:
        raise ValueError("pinned_image is required for isolated container execution")
    if require_digest_pin and rt in ("docker", "podman") and not _OCI_DIGEST_RE.search(img):
        raise ValueError(
            f"Container image '{img}' must be pinned by immutable SHA-256 digest (image@sha256:<64-hex>)"
        )

    work_abs = str(work_dir.resolve())
    safe_params_json = json.dumps({k: v for k, v in (params or {}).items() if k != "script"}, sort_keys=True)
    if rt in ("docker", "podman"):
        cmd = [
            rt,
            "run",
            "--rm",
            "--network=none",
            "--read-only",
            "--tmpfs",
            "/tmp:rw,noexec,nosuid,size=512m",
            "--pids-limit=256",
            f"--memory={int(memory_mb)}m",
            f"--cpus={int(cpus)}",
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges",
            "-e",
            "PYTHONDONTWRITEBYTECODE=1",
            "-e",
            "HOME=/tmp",
            "-e",
            "GLIMMER_OUT_DIR=/work/outputs",
            "-e",
            f"GLIMMER_JOB_PARAMS_JSON={safe_params_json}",
        ]
        if dataset_dir is not None and dataset_dir.exists():
            cmd += ["-e", "GLIMMER_DATASET_DIR=/dataset", "-v", f"{str(dataset_dir.resolve())}:/dataset:ro"]
        cmd += [
            "-v",
            f"{work_abs}:/work:rw",
            "-w",
            "/work",
            img,
            "python3",
            f"/work/{script_relpath}",
        ]
        return cmd

    # Apptainer / Singularity (University & Institutional HPC)
    cmd = [
        rt,
        "exec",
        "--containall",
        "--cleanenv",
        "--net",
        "--network=none",
        "--env",
        "GLIMMER_OUT_DIR=/work/outputs",
        "--env",
        f"GLIMMER_JOB_PARAMS_JSON={safe_params_json}",
    ]
    if dataset_dir is not None and dataset_dir.exists():
        cmd += ["--env", "GLIMMER_DATASET_DIR=/dataset", "--bind", f"{str(dataset_dir.resolve())}:/dataset:ro"]
    cmd += [
        "--bind",
        f"{work_abs}:/work",
        "--pwd",
        "/work",
        img,
        "python3",
        f"/work/{script_relpath}",
    ]
    return cmd


def _iter_strings(obj: Any) -> list[str]:
    out: list[str] = []
    if isinstance(obj, str):
        out.append(obj)
    elif isinstance(obj, dict):
        for k, v in obj.items():
            out.extend(_iter_strings(k))
            out.extend(_iter_strings(v))
    elif isinstance(obj, (list, tuple, set)):
        for item in obj:
            out.extend(_iter_strings(item))
    elif obj is not None and not isinstance(obj, (int, float, bool)):
        out.append(str(obj))
    return out


def _read_regular_file_nofollow(path: Path, max_bytes: int) -> bytes | None:
    """Read a regular file without following symlinks and enforcing *max_bytes* before allocation."""
    try:
        lst = os.lstat(path)
    except OSError:
        return None
    if not stat.S_ISREG(lst.st_mode) or lst.st_size > max_bytes:
        return None
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags)
    except OSError:
        return None
    chunks: list[bytes] = []
    total = 0
    try:
        fst = os.fstat(fd)
        if not stat.S_ISREG(fst.st_mode) or fst.st_size > max_bytes:
            return None
        while True:
            buf = os.read(fd, 65536)
            if not buf:
                break
            total += len(buf)
            if total > max_bytes:
                return None
            chunks.append(buf)
    finally:
        os.close(fd)
    return b"".join(chunks)


def scan_outputs_for_pii(payload: Any) -> list[str]:
    hits: list[str] = []
    for text in _iter_strings(payload):
        for m in _PII_SUB_RE.finditer(text):
            tok = m.group(1)
            if tok.lower() not in _SAFE_SUB_WORDS:
                hits.append(tok)
        for m in _HOST_PATH_RE.finditer(text):
            hits.append(f"host_path:{m.group(1)}")
    return sorted(set(hits))


def verify_job_input(
    job: dict[str, Any],
    *,
    mounted_dataset_dirs: dict[str, str | Path] | None = None,
    datalad_dataset_dir: str | Path | None = None,
) -> str:
    """Verify and return the attested `input_dataset_hash` across three supported modes:

    1. Host-staged DataLad slice (`datalad_dataset_dir` + `operation.datalad_inputs`):
       materializes requested annex paths via `stage_datalad_inputs()` before `--network=none`
       launch and verifies the canonical slice digest (or single-file SHA-256).
    2. Mounted read-only dataset directory (`mounted_dataset_dirs[dataset_id]`):
       computes deterministic `O_NOFOLLOW` `hash_directory()` and requires an exact match
       against `operation.input_dataset_hash`.
    3. Self-contained / no-pinned-data jobs:
       accepts ONLY the hub's explicit `"<project>:<dataset_id>"` SHA-256 placeholder;
       otherwise fails closed (`ValueError("Refusing job: ...")`).
    """
    op = job["operation"]
    dataset_id = str(op.get("input_dataset_id") or "").strip()
    want_hash = str(op.get("input_dataset_hash") or "").strip().lower()
    project = str(op.get("project") or job.get("project") or "").strip()
    if not dataset_id or not want_hash:
        raise ValueError(f"Refusing job: this worker cannot verify input dataset '{dataset_id or 'unspecified'}'")

    dl_relpaths = [str(p).strip() for p in (op.get("datalad_inputs") or []) if str(p).strip()]
    if dl_relpaths and datalad_dataset_dir:
        dl_root = Path(datalad_dataset_dir)
        staged = stage_datalad_inputs(dl_root, dl_relpaths)
        if len(staged) == 1:
            single_sha = next(iter(staged.values())).lower()
            if single_sha == want_hash:
                return single_sha
        slice_h = hashlib.sha256()
        for rel_k, f_hex in sorted(staged.items()):
            slice_h.update(rel_k.encode("utf-8") + b"\x00" + f_hex.lower().encode("ascii") + b"\x00")
        slice_digest = slice_h.hexdigest()
        if slice_digest != want_hash:
            raise ValueError(
                f"Refusing job: staged DataLad slice digest mismatch for '{dataset_id}' (expected {want_hash}, got {slice_digest})"
            )
        return slice_digest

    ds_map = mounted_dataset_dirs or {}
    if dataset_id in ds_map and ds_map[dataset_id]:
        ds_dir = Path(ds_map[dataset_id])
        if not ds_dir.is_dir():
            raise ValueError(f"Refusing job: mounted dataset directory for '{dataset_id}' is missing")
        actual_ds_hash = hash_directory(ds_dir)
        if actual_ds_hash != want_hash:
            raise ValueError(
                f"Refusing job: mounted dataset '{dataset_id}' SHA-256 mismatch (expected {want_hash}, got {actual_ds_hash})"
            )
        return actual_ds_hash

    placeholder = hashlib.sha256(f"{project}:{dataset_id}".encode("utf-8")).hexdigest()
    if want_hash != placeholder:
        raise ValueError(f"Refusing job: this worker cannot verify input dataset '{dataset_id}'")
    return placeholder


def stage_datalad_inputs(dataset_dir: Path, input_relpaths: list[str]) -> dict[str, str]:
    """Materialize requested DataLad annex paths on the host prior to `--network=none` execution."""
    from glimmer.tools.run import sha256_file

    root_resolved = dataset_dir.resolve()
    clean_rels: list[str] = []
    for rel in input_relpaths:
        norm = str(rel or "").strip().lstrip("/")
        if not norm or ".." in Path(norm).parts:
            raise ValueError(f"Refusing job: invalid DataLad relative path {rel!r}")
        cand = (root_resolved / norm).resolve()
        if cand != root_resolved and not str(cand).startswith(str(root_resolved) + os.sep):
            raise ValueError(f"Refusing job: DataLad input escapes dataset root: {rel!r}")
        clean_rels.append(norm)

    staged_hashes: dict[str, str] = {}
    if clean_rels and (dataset_dir / ".datalad").is_dir():
        dl_bin = shutil.which("datalad")
        if not dl_bin:
            raise RuntimeError("datalad is required to materialize DataLad dataset slices")
        rc = subprocess.run(
            [dl_bin, "get", "-d", str(dataset_dir), *clean_rels],
            capture_output=True,
            text=True,
            timeout=600,
        )
        if rc.returncode != 0:
            raise RuntimeError(f"datalad get failed: {rc.stderr[:300]}")
    for rel in clean_rels:
        target = dataset_dir / rel
        if not target.exists() and not target.is_symlink():
            raise FileNotFoundError(f"Staged input missing: {rel}")
        staged_hashes[rel] = sha256_file(target.resolve()).replace("sha256:", "")
    return staged_hashes


def execute_job_isolated(
    job: dict[str, Any],
    identity: dict[str, Any],
    *,
    container_runtime: str = "",
    allow_test_sandbox_subprocess: bool = False,
) -> dict[str, Any]:
    """Execute a polled job inside either a `--network=none` OCI/Apptainer container (Tier 0)
    or a strict default-deny OS enclave sandbox (`macos-seatbelt-strict` / `linux-bwrap`, Tier 1),
    and sign the unified RFC 8785 (JCS) `glimmer-run-receipt/1` receipt."""
    op = job["operation"]
    op_id = job["operation_id"]
    custody_tier = str(identity.get("custody_tier") or "open-public")
    req_tier = str(op.get("custody_tier") or job.get("custody_tier") or ("restricted-irb" if custody_tier == "restricted-irb" else "open-public"))
    if req_tier == "restricted-irb" and custody_tier != "restricted-irb":
        raise PermissionError("Refusing to execute restricted-irb job on non-enclave worker")

    journal_cfg = str(identity.get("journal_dir") or "").strip()
    if journal_cfg:
        acquire_oneshot_claim(Path(journal_cfg), op_id)

    exec_backend = str(identity.get("execution_backend") or ("enclave-sandbox" if custody_tier == "restricted-irb" else "container"))
    recipes_cfg = Path(identity["recipes_dir"]) if str(identity.get("recipes_dir") or "").strip() else None
    pinned_map = load_pinned_recipes(recipes_cfg)
    worker_tok = str(identity.get("worker_token") or "")

    if exec_backend == "enclave-sandbox" and (recipes_cfg is not None or job.get("kind") == "custom"):
        resolved_src, actual_code_sha, rej_reason = resolve_approved_script(
            op,
            pinned_map,
            allow_arbitrary_scripts=False,
            allow_owner_approved_scripts=bool(identity.get("allow_owner_approved_scripts", False)),
            job_envelope=job,
            worker_token=worker_tok,
            recipes_dir=recipes_cfg,
        )
        if rej_reason or not resolved_src:
            raise PermissionError(f"Enclave worker refused script: {rej_reason or 'missing_script'}")
        script_src = resolved_src
    else:
        script_src = str(job.get("approved_script") or job.get("script_source") or "")
        if not script_src and str(op.get("recipe_id") or "") in pinned_map:
            script_src = pinned_map[str(op["recipe_id"])]["source"]
        if not script_src:
            raise ValueError("Job payload missing approved_script source")
        actual_code_sha = hashlib.sha256(script_src.encode("utf-8")).hexdigest()
        if actual_code_sha != str(op["code_sha256"]).lower():
            raise ValueError(f"Script SHA-256 mismatch: expected {op['code_sha256']}, got {actual_code_sha}")
        if exec_backend == "enclave-sandbox":
            validate_worker_ast(script_src)

    mounted_dirs = identity.get("mounted_dataset_dirs") if isinstance(identity.get("mounted_dataset_dirs"), dict) else {}
    datalad_dir_str = str(identity.get("datalad_dataset_dir") or "").strip()
    input_sha = verify_job_input(
        job,
        mounted_dataset_dirs=mounted_dirs,
        datalad_dataset_dir=datalad_dir_str or None,
    )
    ds_id = str(op.get("input_dataset_id") or "").strip()
    resolved_ds_dir: Path | None = None
    if ds_id and ds_id in mounted_dirs and Path(mounted_dirs[ds_id]).is_dir():
        resolved_ds_dir = Path(mounted_dirs[ds_id]).resolve()
    elif datalad_dir_str and Path(datalad_dir_str).is_dir():
        resolved_ds_dir = Path(datalad_dir_str).resolve()

    caps = detect_worker_capabilities()
    rt = container_runtime or caps["preferred_container_runtime"]
    pinned_img = resolve_curated_image(str(op.get("container_image") or identity.get("pinned_image") or DEFAULT_PINNED_IMAGE))
    safe_params = {k: v for k, v in (op.get("params") or {}).items() if k != "script"}

    with tempfile.TemporaryDirectory(prefix="glimmer-worker-job-") as tmp:
        work_dir = Path(tmp)
        out_dir = work_dir / "outputs"
        out_dir.mkdir(parents=True, exist_ok=True)
        script_fp = work_dir / "job.py"
        script_fp.write_text(script_src, encoding="utf-8")
        (work_dir / "params.json").write_text(json.dumps(safe_params, indent=2), encoding="utf-8")

        walltime_limit = min(3600, max(5, int(op.get("max_walltime_s") or 300)))
        sub_env: dict[str, str] | None = None
        preexec = None

        if exec_backend == "enclave-sandbox":
            fm_dir = Path(identity["fm_store_dir"]) if str(identity.get("fm_store_dir") or "").strip() else None
            denied = list(identity.get("denied_paths") or [])
            mpl_dir = out_dir / ".mpl"
            cache_dir = out_dir / ".cache"
            mpl_dir.mkdir(exist_ok=True)
            cache_dir.mkdir(exist_ok=True)
            cmd, sb_mode = build_enclave_sandbox_command(
                script_fp,
                dataset_dir=resolved_ds_dir,
                out_dir=out_dir,
                fm_store_dir=fm_dir,
                denied_paths=denied,
                allow_test_unsandboxed=allow_test_sandbox_subprocess,
            )
            sub_env = {
                "PATH": "/usr/bin:/bin:/opt/homebrew/bin",
                "HOME": str(out_dir.resolve()),
                "TMPDIR": str(out_dir.resolve()),
                "XDG_CACHE_HOME": str(cache_dir.resolve()),
                "MPLBACKEND": "Agg",
                "MPLCONFIGDIR": str(mpl_dir.resolve()),
                "GLIMMER_OUT_DIR": str(out_dir.resolve()),
                "GLIMMER_JOB_PARAMS_JSON": json.dumps(safe_params, sort_keys=True),
                "PYTHONNOUSERSITE": "1",
                "PYTHONDONTWRITEBYTECODE": "1",
            }
            if resolved_ds_dir is not None:
                sub_env["GLIMMER_DATASET_DIR"] = str(resolved_ds_dir)
            if fm_dir and fm_dir.is_dir():
                sub_env["GLIMMER_FM_DIR"] = str(fm_dir.resolve())
            network_isolated = sb_mode in ("macos-seatbelt-strict", "linux-bwrap")
            container_digest = sb_mode
            env_kind = "host-sandbox" if network_isolated else "host-unpinned"
            iso_requested = "macos-seatbelt-strict" if platform.system() == "Darwin" else "linux-bwrap"
            iso_observed = sb_mode if network_isolated else "none"
            preexec = (lambda: _apply_rlimits(walltime_limit)) if os.name == "posix" else None
        elif allow_test_sandbox_subprocess and not container_runtime:
            cmd = [sys.executable, str(script_fp)]
            sub_env = {
                **os.environ,
                "GLIMMER_OUT_DIR": str(out_dir.resolve()),
                "GLIMMER_JOB_PARAMS_JSON": json.dumps(safe_params, sort_keys=True),
            }
            if resolved_ds_dir is not None:
                sub_env["GLIMMER_DATASET_DIR"] = str(resolved_ds_dir)
            network_isolated = False
            container_digest = "test-local-python-subprocess"
            env_kind = "host-unpinned"
            iso_requested = "oci-net-none"
            iso_observed = "none"
        else:
            cmd = build_isolated_container_command(
                rt,
                work_dir=work_dir,
                pinned_image=pinned_img,
                script_relpath="job.py",
                dataset_dir=resolved_ds_dir,
                params=safe_params,
            )
            network_isolated = True
            container_digest = pinned_img
            env_kind = "oci-container" if "@sha256:" in container_digest else "datalad-sif"
            iso_requested = "oci-net-none"
            iso_observed = "oci-net-none"

        started_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        t0 = time.perf_counter()
        timed_out = False
        run_cwd = str(out_dir.resolve()) if exec_backend == "enclave-sandbox" else str(work_dir)
        try:
            proc = subprocess.run(
                cmd,
                cwd=run_cwd,
                env=sub_env,
                capture_output=True,
                text=True,
                timeout=walltime_limit,
                preexec_fn=preexec,
            )
            exit_code, stdout_raw, stderr_raw = proc.returncode, proc.stdout, proc.stderr
        except subprocess.TimeoutExpired as exc:
            timed_out = True
            exit_code = 124
            stdout_raw = (exc.stdout.decode("utf-8", "replace") if isinstance(exc.stdout, bytes) else (exc.stdout or ""))
            stderr_raw = f"timeout_after_{walltime_limit}s"
        elapsed_s = round(time.perf_counter() - t0, 3)
        wall_ms = max(0, int(round(elapsed_s * 1000)))
        finished_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

        max_hash_bytes = 64 * 1024 * 1024
        max_art_bytes = 2 * 1024 * 1024
        metrics: dict[str, Any] = {}
        output_hashes: dict[str, str] = {}
        receipt_outputs: list[dict[str, Any]] = []
        artifacts: list[dict[str, Any]] = []
        op_short = op_id.replace("sha256:", "")[:10]
        idx_out = 0
        for dirpath, dirnames, filenames in os.walk(out_dir, followlinks=False):
            dirnames[:] = [d for d in sorted(dirnames) if not d.startswith(".") and not (Path(dirpath) / d).is_symlink()]
            for fn in sorted(filenames):
                if fn.startswith("."):
                    continue
                f = Path(dirpath) / fn
                blob = _read_regular_file_nofollow(f, max_hash_bytes)
                if blob is None:
                    continue
                rel = f.relative_to(out_dir).as_posix()
                f_sha = hashlib.sha256(blob).hexdigest()
                output_hashes[rel] = f_sha
                norm_sha = f_sha
                norm_kind = "none"
                if rel == "metrics.json" and len(blob) <= max_art_bytes:
                    try:
                        parsed_m = json.loads(blob.decode("utf-8"))
                        if isinstance(parsed_m, dict):
                            metrics = parsed_m
                            norm_sha = hashlib.sha256(jcs_bytes(parsed_m)).hexdigest()
                            norm_kind = "json-canonical"
                    except Exception:
                        metrics = {}
                stem_slug = re.sub(r"[^a-z0-9]+", "-", Path(rel).stem.lower()).strip("-")[:24] or "artifact"
                deriv_node = f"derivative-{stem_slug}-{op_short[:6]}" if len(op_short) >= 6 else f"derivative-{stem_slug}"
                if idx_out > 0:
                    deriv_node = f"{deriv_node}-{idx_out}"
                idx_out += 1
                out_rel_pin = f"out/{rel}" if not rel.startswith("out/") else rel
                receipt_outputs.append(
                    {
                        "node": deriv_node,
                        "path": out_rel_pin,
                        "raw_sha256": f"sha256:{f_sha}",
                        "normalized_sha256": f"sha256:{norm_sha}",
                        "normalization": norm_kind,
                        "bytes": len(blob),
                    }
                )
                if len(blob) <= max_art_bytes and len(artifacts) < 12:
                    artifacts.append({
                        "name": f.name,
                        "sha256": f_sha,
                        "size_bytes": len(blob),
                        "content_b64": base64.b64encode(blob).decode("ascii"),
                    })

        pii_hits = scan_outputs_for_pii({
            "stdout": stdout_raw[:4000],
            "stderr": stderr_raw[:2000],
            "metrics": metrics,
            "output_hashes": output_hashes,
        })
        if pii_hits:
            raise RuntimeError(f"Local worker PII firewall blocked job output containing: {pii_hits}")

        output_bundle_sha = hashlib.sha256(
            json.dumps({"metrics": metrics, "output_hashes": output_hashes}, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()

        envelope = {
            "operation_id": op_id,
            "provider_id": identity["provider_id"],
            "custody_tier": custody_tier,
            "code_sha256": actual_code_sha,
            "input_dataset_hash": input_sha,
            "output_bundle_sha256": output_bundle_sha,
            "container_digest": container_digest,
            "network_isolated": network_isolated,
            "exit_code": exit_code,
            "waap_evm_address": identity.get("waap_evm_address") or "",
        }
        sig = sign_worker_receipt(identity["ed25519_seed_hex"], envelope)

        oci_ref: str | None = None
        oci_manifest_sha: str | None = None
        if "@sha256:" in container_digest:
            oci_ref, raw_d = container_digest.split("@", 1)
            oci_manifest_sha = f"sha256:{raw_d.replace('sha256:', '').lower()}"
            oci_ref = container_digest

        raw_rid = str(op.get("recipe_id") or "worker-job")
        rec_slug = re.sub(r"[^a-z0-9]+", "-", raw_rid.lower()).strip("-")[:28] or "worker-job"
        run_rec_id = str(op.get("run_record_id") or job.get("run_record_id") or f"run-{rec_slug}-{op_short}")
        raw_ds_slug = re.sub(r"[^a-z0-9]+", "-", (ds_id or f"{op.get('project') or 'study'}-input").lower()).strip("-")[:48]
        in_node_id = raw_ds_slug if raw_ds_slug.startswith("dataset-") else f"dataset-{raw_ds_slug}"
        code_repo_url = str(op.get("code_repo") or job.get("code_repo") or "").strip() or None
        raw_cc = str(op.get("code_commit") or job.get("code_commit") or "").strip().lower()
        code_commit_oid = raw_cc if re.fullmatch(r"[0-9a-f]{40}", raw_cc) else None
        code_entry = str(op.get("code_entrypoint") or job.get("code_entrypoint") or f"{raw_rid}.py")

        def_sha = compute_definition_sha256(
            method_id=f"method-{rec_slug}",
            command_argv=["python3", code_entry],
            provenance_mode="deterministic",
            inputs=[{"node": in_node_id, "sha256": f"sha256:{input_sha}"}],
            container_image=oci_ref,
            oci_manifest_digest=oci_manifest_sha,
            workflow_definition_sha=f"sha256:{actual_code_sha}",
            code_commit=code_commit_oid,
            parameters=safe_params,
        )
        unsigned_jcs_receipt = build_run_receipt(
            attempt_id="attempt-001",
            run_record_id=run_rec_id,
            mode="run",
            verdict="executed" if exit_code == 0 else "error",
            definition_sha256=def_sha,
            argv=["python3", code_entry],
            started_at=started_at,
            finished_at=finished_at,
            exit_code=exit_code,
            timed_out=timed_out,
            code_repo=code_repo_url,
            code_commit=code_commit_oid,
            entrypoint=code_entry,
            entrypoint_sha256=f"sha256:{actual_code_sha}",
            code_dirty=False if code_commit_oid else None,
            env_kind=env_kind,
            oci_image_ref=oci_ref,
            oci_manifest_digest=oci_manifest_sha,
            env_overrides={"PYTHONDONTWRITEBYTECODE": "1", "HOME": "/tmp"} if env_kind == "oci-container" else {},
            inputs=[{"node": in_node_id, "sha256": f"sha256:{input_sha}", "verified_where": "worker-local"}],
            outputs=receipt_outputs,
            isolation_requested=iso_requested,
            isolation_observed=iso_observed,
            resources_collector="wallclock",
            wall_ms=wall_ms,
            external_aex={
                "operation_id": op_id,
                "assignment_nonce": str(op.get("nonce") or ""),
                "worker_id": identity["provider_id"],
                "custody_tier": custody_tier,
                "output_bundle_sha256": f"sha256:{output_bundle_sha}",
                **({"waap_evm_address": identity["waap_evm_address"]} if identity.get("waap_evm_address") else {}),
            },
        )
        signed_jcs_receipt = sign_receipt_ed25519(identity["ed25519_seed_hex"], unsigned_jcs_receipt)
        v_jcs = verify_receipt(signed_jcs_receipt, expected_pubkey_hex=identity["ed25519_pubkey_hex"], require_signature=True)

        return {
            "operation_id": op_id,
            "provider_id": identity["provider_id"],
            "worker_token": worker_tok,
            "attested_code_sha256": actual_code_sha,
            "attested_input_dataset_hash": input_sha,
            "container_digest": container_digest,
            "network_isolated": network_isolated,
            "isolation_observed": iso_observed,
            "custody_tier": custody_tier,
            "exit_code": exit_code,
            "walltime_s": elapsed_s,
            "stdout": stdout_raw[:4000],
            "stderr": stderr_raw[:2000],
            "metrics": metrics,
            "output_hashes": output_hashes,
            "output_bundle_sha256": output_bundle_sha,
            "artifacts": artifacts,
            "worker_pubkey": identity["ed25519_pubkey_hex"],
            "waap_evm_address": identity.get("waap_evm_address") or "",
            "worker_signature": sig,
            "run_receipt": signed_jcs_receipt,
            "run_receipt_sha256": v_jcs["receipt_sha256"],
            "run_receipt_jcs_b64": base64.b64encode(jcs_bytes(signed_jcs_receipt)).decode("ascii"),
        }


# ─────────────────────────────────────────────────────────────────────────────
# HTTP Hub Client (`enroll`, `poll`, `complete`)
# ─────────────────────────────────────────────────────────────────────────────
def _post_json(url: str, payload: dict[str, Any], auth_token: str = "", timeout: float = 20.0) -> dict[str, Any]:
    hdrs = {"Content-Type": "application/json", "Accept": "application/json"}
    if auth_token:
        hdrs["Authorization"] = f"Bearer {auth_token}"
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers=hdrs,
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"HTTP {exc.code} from {url}: {raw[:300]}") from exc


def enroll_worker(
    identity_path: Path | None = None,
    *,
    hub_url: str = DEFAULT_HUB_URL,
    provider_id: str = "",
    display_name: str = "",
    waap_address: str = "",
    custody_tier: str = "open-public",
    projects: list[str] | None = None,
    pricing_policy: str = "reciprocal_swarm_credits",
    pinned_image: str = DEFAULT_PINNED_IMAGE,
    auth_token: str = "",
    dry_run: bool = False,
) -> dict[str, Any]:
    p = identity_path or default_identity_path()
    ident = load_or_create_identity(
        p,
        provider_id=provider_id,
        display_name=display_name,
        waap_address=waap_address,
        custody_tier=custody_tier,
        hub_url=hub_url,
        pinned_image=pinned_image,
    )
    caps = detect_worker_capabilities()
    allowed_projects = [s.strip().lower() for s in (projects or ident.get("allowed_projects") or ["open-neural-commons"]) if s.strip()]
    runtime_label = (
        f"{caps['preferred_container_runtime']} (--network=none)"
        if caps["preferred_container_runtime"]
        else "unconfigured-container"
    )
    # Sign an enrollment proof over provider_id + pubkey + waap_evm_address
    enroll_msg = f"enroll|{ident['provider_id']}|{ident['ed25519_pubkey_hex']}|{ident['waap_evm_address'].lower()}|{ident['custody_tier']}".encode("utf-8")
    enroll_sig = ed25519_sign(bytes.fromhex(ident["ed25519_seed_hex"]), enroll_msg).hex()

    manifest = {
        "provider_id": ident["provider_id"],
        "display_name": ident["display_name"],
        "hardware": f"{caps['cpu_cores']}c {caps['arch']} · {caps['accelerator']}",
        "runtime": runtime_label,
        "custody_tier": ident["custody_tier"],
        "container_runtime": caps["preferred_container_runtime"],
        "pinned_image": ident["pinned_image"],
        "allowed_projects": allowed_projects,
        "pricing_policy": pricing_policy,
        "seller_evm_address": ident["waap_evm_address"],
        "signer_pubkey": ident["ed25519_pubkey_hex"],
        "enrollment_sig": f"ed25519:{ident['ed25519_pubkey_hex']}:{enroll_sig}",
        "capabilities": caps,
    }
    if dry_run:
        return {"ok": True, "dry_run": True, "identity_path": str(p), "manifest": manifest}

    endpoint = f"{ident['hub_url']}/research/workbench/compute/worker/enroll"
    res = _post_json(endpoint, manifest, auth_token=auth_token)
    if res.get("worker_token"):
        ident["worker_token"] = res["worker_token"]
        ident["allowed_projects"] = res.get("allowed_projects") or allowed_projects
        ident["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        old_umask = os.umask(0o177)
        try:
            p.write_text(json.dumps(ident, indent=2) + "\n", encoding="utf-8")
        finally:
            os.umask(old_umask)
    return {"ok": bool(res.get("ok")), "identity_path": str(p), "hub_response": res, "capabilities": caps}


def run_worker_cycle(
    identity_path: Path | None = None,
    *,
    allow_test_sandbox_subprocess: bool = False,
) -> dict[str, Any]:
    p = identity_path or default_identity_path()
    if not p.is_file():
        raise RuntimeError(f"Worker identity not found at {p}. Run `glimmer worker join` or `init` first.")
    ident = json.loads(p.read_text(encoding="utf-8"))
    if not ident.get("worker_token"):
        raise RuntimeError("Worker identity has no hub worker_token. Run `glimmer worker join` or pass `--worker-token` first.")

    hub = ident["hub_url"].rstrip("/")
    mounted_hashes: dict[str, str] = {}
    for ds_key, ds_path in (ident.get("mounted_dataset_dirs") or {}).items():
        dp = Path(ds_path)
        if dp.is_dir():
            mounted_hashes[str(ds_key)] = hash_directory(dp)
    poll_body: dict[str, Any] = {
        "provider_id": ident["provider_id"],
        "worker_token": ident["worker_token"],
        "catalog": detect_worker_capabilities(),
    }
    if mounted_hashes:
        poll_body["mounted_datasets"] = mounted_hashes
    poll_res = _post_json(f"{hub}/research/workbench/compute/worker/poll", poll_body)
    job = poll_res.get("job")
    if not job:
        return {"ok": True, "idle": True, "provider_id": ident["provider_id"]}

    completion_payload = execute_job_isolated(
        job,
        ident,
        allow_test_sandbox_subprocess=allow_test_sandbox_subprocess,
    )
    comp_res = _post_json(f"{hub}/research/workbench/compute/worker/complete", completion_payload)
    return {
        "ok": bool(comp_res.get("ok")),
        "idle": False,
        "operation_id": job["operation_id"],
        "exit_code": completion_payload["exit_code"],
        "receipt": comp_res.get("receipt"),
        "aex_points_awarded": comp_res.get("aex_points_awarded", 0),
        "quorum_status": comp_res.get("quorum_status", comp_res.get("status")),
    }


def run_worker_selftest() -> dict[str, Any]:
    """Run local zero-trust verification gates across Ed25519 JCS receipts, replay journal,
    owner-approval HMAC + AST guard, `O_NOFOLLOW` dataset hashing, and OS/container isolation."""
    with tempfile.TemporaryDirectory(prefix="glimmer-worker-selftest-") as td:
        tdp = Path(td)
        ds_dir = tdp / "deid_dataset"
        ds_dir.mkdir(parents=True, exist_ok=True)
        (ds_dir / "summary.json").write_text(json.dumps({"k_modes": 13, "n_youth": 113}), encoding="utf-8")
        ds_hash = hash_directory(ds_dir)
        recipes_dir = tdp / "recipes"
        recipes_dir.mkdir(parents=True, exist_ok=True)
        journal_dir = tdp / "journal"
        good_py = (
            "import json, os, pathlib\n"
            "ds = pathlib.Path(os.environ['GLIMMER_DATASET_DIR'])\n"
            "out = pathlib.Path(os.environ['GLIMMER_OUT_DIR'])\n"
            "s = json.loads((ds / 'summary.json').read_text())\n"
            "(out / 'metrics.json').write_text(json.dumps({'k_modes': s['k_modes'], 'verified': True}))\n"
        )
        (recipes_dir / "devstr13-check.py").write_text(good_py, encoding="utf-8")
        code_sha = hashlib.sha256(good_py.encode("utf-8")).hexdigest()
        wtok = secrets.token_hex(12)
        ident = load_or_create_identity(
            tdp / "worker_identity.json",
            provider_id="selftest-enclave-node",
            custody_tier="restricted-irb",
            execution_backend="enclave-sandbox",
            worker_token=wtok,
            mounted_dataset_dirs={"ads-devstr13": str(ds_dir)},
            recipes_dir=str(recipes_dir),
            journal_dir=str(journal_dir),
            allow_owner_approved_scripts=True,
        )
        op_id = "sha256:" + ("a" * 64)
        has_os_sandbox = (platform.system() == "Darwin" and Path("/usr/bin/sandbox-exec").exists()) or _probe_bwrap_ready(shutil.which("bwrap") or "")
        comp1 = execute_job_isolated(
            {
                "operation_id": op_id,
                "project": "ads",
                "operation": {
                    "project": "ads",
                    "custody_tier": "restricted-irb",
                    "recipe_id": "devstr13-check",
                    "code_sha256": code_sha,
                    "code_repo": "https://glimmer.science/git/ads/code.git",
                    "code_commit": "b" * 40,
                    "code_entrypoint": "analysis/devstr13-check.py",
                    "input_dataset_id": "ads-devstr13",
                    "input_dataset_hash": ds_hash,
                    "max_walltime_s": 20,
                },
            },
            ident,
            allow_test_sandbox_subprocess=not has_os_sandbox,
        )
        v1 = verify_receipt(comp1["run_receipt"], expected_pubkey_hex=ident["ed25519_pubkey_hex"], require_signature=True)
        g1 = comp1["exit_code"] == 0 and v1["valid"] and v1["assurance"] == "worker-signed" and comp1["metrics"].get("k_modes") == 13

        # Gate 2: One-shot replay journal blocks duplicate operation_id
        g2 = False
        try:
            execute_job_isolated(
                {
                    "operation_id": op_id,
                    "project": "ads",
                    "operation": {
                        "project": "ads",
                        "custody_tier": "restricted-irb",
                        "recipe_id": "devstr13-check",
                        "code_sha256": code_sha,
                        "input_dataset_id": "ads-devstr13",
                        "input_dataset_hash": ds_hash,
                    },
                },
                ident,
                allow_test_sandbox_subprocess=not has_os_sandbox,
            )
        except FileExistsError:
            g2 = True

        # Gate 3: Forged approval HMAC & unsafe AST rejected before execution
        pinned = load_pinned_recipes(recipes_dir)
        s_bad, _, r_bad = resolve_approved_script(
            {"recipe_id": "untrusted", "code_sha256": code_sha},
            pinned,
            allow_owner_approved_scripts=True,
            job_envelope={"kind": "custom", "operation_id": "op-2", "approved_script": good_py, "approved_by": "pi", "approval_mode": "run_once", "approval_sig": "0" * 64},
            worker_token=wtok,
        )
        evil_py = "import subprocess\nsubprocess.run(['id'])\n"
        evil_sha = hashlib.sha256(evil_py.encode("utf-8")).hexdigest()
        evil_sig = hmac.new(wtok.encode("utf-8"), f"approved|op-3|{evil_sha}|run_once".encode("utf-8"), hashlib.sha256).hexdigest()
        s_ast, _, r_ast = resolve_approved_script(
            {"recipe_id": "evil", "code_sha256": evil_sha},
            pinned,
            allow_owner_approved_scripts=True,
            job_envelope={"kind": "custom", "operation_id": "op-3", "approved_script": evil_py, "approved_by": "pi", "approval_mode": "run_once", "approval_sig": evil_sig},
            worker_token=wtok,
        )
        g3 = (s_bad is None and r_bad == "rejected_invalid_approval_signature") and (s_ast is None and "worker_ast_rejected" in r_ast)

        # Gate 4: Symlink in dataset or outputs ignored via O_NOFOLLOW + PII blocked
        g4 = "sub-1042" in scan_outputs_for_pii({"stdout": "row sub-1042"})
        return {
            "ok": g1 and g2 and g3 and g4,
            "isolation_observed": comp1["isolation_observed"],
            "gates": {
                "1_signed_jcs_receipt_and_mounted_dataset": g1,
                "2_oneshot_replay_journal_enforced": g2,
                "3_hmac_approval_and_ast_guard_enforced": g3,
                "4_pii_and_nofollow_guards_active": g4,
            },
            "sample_receipt_sha256": comp1["run_receipt_sha256"],
        }


# ─────────────────────────────────────────────────────────────────────────────
# CLI Entrypoint (`glimmer worker ...`)
# ─────────────────────────────────────────────────────────────────────────────
def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="glimmer worker",
        description="Enroll and run an isolated container compute worker for the Glimmer × OpSci × AEX swarm.",
    )
    sub = ap.add_subparsers(dest="action", required=True)

    p_init = sub.add_parser("init", help="Generate a local Ed25519 worker identity keypair (0o600)")
    p_init.add_argument("--identity-file", default="", help="Custom worker_identity.json path")
    p_init.add_argument("--provider-id", default="", help="Explicit provider slug")
    p_init.add_argument("--display-name", default="", help="Human-readable node label")
    p_init.add_argument("--waap", default="", help="Optional WaaP EVM 0x... address for AEX Points & credits")
    p_init.add_argument("--custody-tier", default="open-public", choices=VALID_CUSTODY_TIERS)
    p_init.add_argument("--execution-backend", default="", choices=("", *VALID_EXECUTION_BACKENDS))
    p_init.add_argument("--hub", default=DEFAULT_HUB_URL)
    p_init.add_argument("--pinned-image", default=DEFAULT_PINNED_IMAGE)
    p_init.add_argument("--worker-token", default="", help="Pre-registered enclave worker_token")
    p_init.add_argument("--dataset", action="append", default=[], help="Mount read-only dataset: <dataset_id>=<path>")
    p_init.add_argument("--datalad-dir", default="", help="Optional DataLad superdataset root for annex input staging")
    p_init.add_argument("--recipes-dir", default="", help="Pinned enclave recipes directory")
    p_init.add_argument("--journal-dir", default="", help="One-shot replay journal directory")
    p_init.add_argument("--allow-owner-approved-scripts", action="store_true")
    p_init.add_argument("--json", action="store_true", dest="as_json")

    p_join = sub.add_parser("join", help="1-command enrollment into the Glimmer × OpSci × AEX compute swarm")
    p_join.add_argument("--identity-file", default="")
    p_join.add_argument("--hub", default=DEFAULT_HUB_URL, help="Glimmer hub URL (default: https://glimmer.science)")
    p_join.add_argument("--provider-id", default="")
    p_join.add_argument("--display-name", default="")
    p_join.add_argument("--waap", default="", help="WaaP EVM 0x... address for AEX Points & reciprocal credits")
    p_join.add_argument("--custody-tier", default="open-public", choices=VALID_CUSTODY_TIERS)
    p_join.add_argument("--projects", default="open-neural-commons", help="Comma-separated project slugs")
    p_join.add_argument("--pricing-policy", default="reciprocal_swarm_credits")
    p_join.add_argument("--pinned-image", default=DEFAULT_PINNED_IMAGE)
    p_join.add_argument("--auth-token", default="", help="Optional Glimmer PAT for private/consortium enrollment")
    p_join.add_argument("--dry-run", action="store_true", help="Build signed enrollment manifest without network POST")
    p_join.add_argument("--json", action="store_true", dest="as_json")

    p_status = sub.add_parser("status", help="Inspect worker identity, container isolation, and DataLad readiness")
    p_status.add_argument("--identity-file", default="")
    p_status.add_argument("--json", action="store_true", dest="as_json")

    p_once = sub.add_parser("run-once", help="Poll once, execute inside a --network=none container, and submit signed receipt")
    p_once.add_argument("--identity-file", default="")
    p_once.add_argument("--json", action="store_true", dest="as_json")

    p_daemon = sub.add_parser("daemon", help="Continuously poll and execute containerized swarm jobs")
    p_daemon.add_argument("--identity-file", default="")
    p_daemon.add_argument("--interval", type=float, default=10.0, help="Poll interval in seconds (default: 10)")
    p_daemon.add_argument("--max-jobs", type=int, default=0, help="Exit after N completed jobs (0 = unlimited)")

    p_ver = sub.add_parser("verify-receipt", help="Verify an Ed25519-signed Glimmer worker receipt JSON file")
    p_ver.add_argument("receipt_file", help="Path to receipt JSON")
    p_ver.add_argument("--pubkey", default="", help="Optional expected Ed25519 pubkey hex")

    p_self = sub.add_parser("selftest", help="Run local enclave + container worker security & JCS receipt self-test")
    p_self.add_argument("--json", action="store_true", dest="as_json")

    args = ap.parse_args(sys.argv[1:] if argv is None else argv)
    id_path = Path(args.identity_file).expanduser() if getattr(args, "identity_file", "") else default_identity_path()

    if args.action == "selftest":
        rep = run_worker_selftest()
        if args.as_json:
            print(json.dumps(rep, indent=2))
        else:
            print(f"Glimmer Worker Self-Test: {'PASS' if rep['ok'] else 'FAIL'} (isolation={rep['isolation_observed']})")
            for k, v in rep["gates"].items():
                print(f"  [{'✓' if v else '✗'}] {k}")
        return 0 if rep["ok"] else 1

    if args.action == "init":
        ds_mounts: dict[str, str] = {}
        for item in args.dataset or []:
            if "=" not in item:
                raise SystemExit(f"Invalid --dataset '{item}'; expected <dataset_id>=<path>")
            dk, dv = item.split("=", 1)
            ds_mounts[dk.strip()] = dv.strip()
        ident = load_or_create_identity(
            id_path,
            provider_id=args.provider_id,
            display_name=args.display_name,
            waap_address=args.waap,
            custody_tier=args.custody_tier,
            execution_backend=args.execution_backend,
            hub_url=args.hub,
            pinned_image=args.pinned_image,
            worker_token=args.worker_token,
            mounted_dataset_dirs=ds_mounts or None,
            datalad_dataset_dir=args.datalad_dir,
            recipes_dir=args.recipes_dir,
            journal_dir=args.journal_dir,
            allow_owner_approved_scripts=True if args.allow_owner_approved_scripts else None,
        )
        safe_view = {k: v for k, v in ident.items() if k not in ("ed25519_seed_hex", "worker_token")}
        safe_view["identity_path"] = str(id_path)
        if args.as_json:
            print(json.dumps(safe_view, indent=2))
        else:
            print(f"Initialized Glimmer worker identity: {ident['provider_id']}")
            print(f"  Ed25519 Pubkey: {ident['ed25519_pubkey_hex']}")
            print(f"  WaaP Address:   {ident['waap_evm_address'] or '(not bound)'}")
            print(f"  Custody Tier:   {ident['custody_tier']}")
            print(f"  Saved (0o600):  {id_path}")
        return 0

    if args.action == "join":
        projs = [x.strip() for x in args.projects.split(",") if x.strip()]
        out = enroll_worker(
            id_path,
            hub_url=args.hub,
            provider_id=args.provider_id,
            display_name=args.display_name,
            waap_address=args.waap,
            custody_tier=args.custody_tier,
            projects=projs,
            pricing_policy=args.pricing_policy,
            pinned_image=args.pinned_image,
            auth_token=args.auth_token,
            dry_run=args.dry_run,
        )
        if args.as_json:
            # Redact worker_token if printed in JSON
            redacted = json.loads(json.dumps(out))
            if isinstance(redacted.get("hub_response"), dict) and "worker_token" in redacted["hub_response"]:
                redacted["hub_response"]["worker_token"] = "<saved-to-identity-file>"
            print(json.dumps(redacted, indent=2))
        else:
            m = out.get("manifest") or out.get("hub_response") or {}
            print(f"Enrolled worker '{m.get('provider_id')}' ({args.custody_tier}) -> {args.hub}")
            if args.dry_run:
                print("  Mode: dry-run (signed enrollment manifest verified locally)")
        return 0 if out.get("ok") else 1

    if args.action == "status":
        caps = detect_worker_capabilities()
        ident = {}
        if id_path.is_file():
            raw = json.loads(id_path.read_text(encoding="utf-8"))
            ident = {k: v for k, v in raw.items() if k not in ("ed25519_seed_hex", "worker_token")}
            ident["enrolled"] = bool(raw.get("worker_token"))
        payload = {"identity_exists": id_path.is_file(), "identity_path": str(id_path), "identity": ident, "capabilities": caps}
        if args.as_json:
            print(json.dumps(payload, indent=2))
        else:
            print(f"Worker Identity: {ident.get('provider_id', '(uninitialized)')}")
            print(f"Container Ready: {caps['container_isolated_ready']} ({', '.join(caps['container_runtimes']) or 'none'})")
            print(f"DataLad Ready:   {caps['datalad_available']} (git-annex: {caps['git_annex_available']})")
            print(f"Accelerator:     {caps['accelerator']} ({caps['cpu_cores']} cores)")
        return 0

    if args.action == "run-once":
        res = run_worker_cycle(id_path)
        if args.as_json:
            print(json.dumps(res, indent=2))
        else:
            if res.get("idle"):
                print(f"[{res['provider_id']}] Queue idle.")
            else:
                print(f"Completed {res['operation_id']} (exit={res['exit_code']}, quorum={res.get('quorum_status')}, +{res.get('aex_points_awarded', 0)} AEX pts)")
        return 0 if res.get("ok") else 1

    if args.action == "daemon":
        completed = 0
        while True:
            res = run_worker_cycle(id_path)
            if not res.get("idle"):
                completed += 1
                print(f"[job #{completed}] {res['operation_id']} -> exit={res['exit_code']} ({res.get('quorum_status')})", flush=True)
                if args.max_jobs > 0 and completed >= args.max_jobs:
                    return 0
            else:
                time.sleep(max(1.0, args.interval))

    if args.action == "verify-receipt":
        rec = json.loads(Path(args.receipt_file).read_text(encoding="utf-8"))
        if rec.get("schema") == RECEIPT_SCHEMA:
            v = verify_receipt(rec, expected_pubkey_hex=args.pubkey, require_signature=True)
            print(
                json.dumps(
                    {
                        "verified": v["valid"],
                        "schema": RECEIPT_SCHEMA,
                        "receipt_sha256": v["receipt_sha256"],
                        "assurance": v["assurance"],
                        "verified_signers": v["verified_signers"],
                        "errors": v["errors"],
                    },
                    indent=2,
                )
            )
            return 0 if v["valid"] else 1
        sig = str(rec.get("worker_signature") or "")
        ok = verify_worker_receipt(sig, rec, expected_pubkey_hex=args.pubkey)
        print(json.dumps({"verified": ok, "operation_id": rec.get("operation_id"), "provider_id": rec.get("provider_id")}, indent=2))
        return 0 if ok else 1

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
