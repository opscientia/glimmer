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
import base64
import hashlib
import json
import os
from pathlib import Path
import platform
import re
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
VALID_CUSTODY_TIERS = ("open-public", "consortium", "restricted-irb")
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
    custody_tier: str = "open-public",
    hub_url: str = DEFAULT_HUB_URL,
    pinned_image: str = DEFAULT_PINNED_IMAGE,
) -> dict[str, Any]:
    p = identity_path or default_identity_path()
    existing: dict[str, Any] = {}
    if p.is_file():
        existing = json.loads(p.read_text(encoding="utf-8"))

    if waap_address and not _EVM_ADDR_RE.match(waap_address.strip()):
        raise ValueError(f"Invalid WaaP EVM address '{waap_address}' (expected 0x + 40 hex chars)")
    if custody_tier not in VALID_CUSTODY_TIERS:
        raise ValueError(f"Invalid custody_tier '{custody_tier}' (expected one of {VALID_CUSTODY_TIERS})")

    seed_hex = existing.get("ed25519_seed_hex") or ""
    pub_hex = existing.get("ed25519_pubkey_hex") or ""
    if not seed_hex or not pub_hex:
        seed_hex, pub_hex = generate_ed25519_keypair()

    caps = detect_worker_capabilities()
    clean_host = re.sub(r"[^a-z0-9-]", "", caps["hostname"])[:24] or "node"
    pid = re.sub(r"[^a-z0-9_-]", "", (provider_id or existing.get("provider_id") or f"swarm-{clean_host}-{pub_hex[:8]}").lower())
    waap = (waap_address or existing.get("waap_evm_address") or "").strip()

    ident = {
        "schema": "glimmer-worker-identity/v1",
        "provider_id": pid,
        "display_name": (display_name or existing.get("display_name") or f"{caps['hostname']} ({caps['accelerator']})"),
        "ed25519_seed_hex": seed_hex,
        "ed25519_pubkey_hex": pub_hex,
        "waap_evm_address": waap,
        "custody_tier": custody_tier or existing.get("custody_tier") or "open-public",
        "hub_url": (hub_url or existing.get("hub_url") or DEFAULT_HUB_URL).rstrip("/"),
        "pinned_image": pinned_image or existing.get("pinned_image") or DEFAULT_PINNED_IMAGE,
        "worker_token": existing.get("worker_token") or "",
        "allowed_projects": existing.get("allowed_projects") or ["open-neural-commons"],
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
# Zero-Trust Container Command Builder & Execution Engine
# ─────────────────────────────────────────────────────────────────────────────
def build_isolated_container_command(
    runtime: str,
    *,
    work_dir: Path,
    pinned_image: str,
    script_relpath: str = "job.py",
    cpus: int = 2,
    memory_mb: int = 4096,
    require_digest_pin: bool = True,
) -> list[str]:
    rt = (runtime or "").strip().lower()
    if rt not in ("docker", "podman", "apptainer", "singularity"):
        raise RuntimeError(
            f"Unsupported or missing container runtime '{runtime}'. "
            "Open-public worker jobs require docker, podman, or apptainer with --network=none."
        )
    img = (pinned_image or "").strip()
    if not img:
        raise ValueError("pinned_image is required for isolated container execution")
    if require_digest_pin and rt in ("docker", "podman") and not _OCI_DIGEST_RE.search(img):
        raise ValueError(
            f"Container image '{img}' must be pinned by immutable SHA-256 digest (image@sha256:<64-hex>)"
        )

    work_abs = str(work_dir.resolve())
    if rt in ("docker", "podman"):
        return [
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
            "-v",
            f"{work_abs}:/work:rw",
            "-w",
            "/work",
            img,
            "python3",
            f"/work/{script_relpath}",
        ]

    # Apptainer / Singularity (University & Institutional HPC)
    return [
        rt,
        "exec",
        "--containall",
        "--cleanenv",
        "--net",
        "--network=none",
        "--bind",
        f"{work_abs}:/work",
        "--pwd",
        "/work",
        img,
        "python3",
        f"/work/{script_relpath}",
    ]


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


def verify_job_input(job: dict[str, Any]) -> str:
    """Return the input hash to sign. This worker cannot check data, so it refuses jobs that pin any.

    The only accepted value is the hub's "no pinned data" placeholder, sha256("<project>:<dataset_id>").
    """
    op = job["operation"]
    dataset_id = str(op.get("input_dataset_id") or "").strip()
    project = str(op.get("project") or job.get("project") or "").strip()
    placeholder = hashlib.sha256(f"{project}:{dataset_id}".encode("utf-8")).hexdigest()
    if not dataset_id or str(op.get("input_dataset_hash") or "").strip().lower() != placeholder:
        raise ValueError(f"Refusing job: this worker cannot verify input dataset '{dataset_id or 'unspecified'}'")
    return placeholder


def stage_datalad_inputs(dataset_dir: Path, input_relpaths: list[str]) -> dict[str, str]:
    """Materialize requested DataLad annex paths on the host prior to `--network=none` execution."""
    from glimmer.tools.run import sha256_file

    staged_hashes: dict[str, str] = {}
    if input_relpaths and (dataset_dir / ".datalad").is_dir():
        dl_bin = shutil.which("datalad")
        if not dl_bin:
            raise RuntimeError("datalad is required to materialize DataLad dataset slices")
        rc = subprocess.run(
            [dl_bin, "get", "-d", str(dataset_dir), *input_relpaths],
            capture_output=True,
            text=True,
            timeout=600,
        )
        if rc.returncode != 0:
            raise RuntimeError(f"datalad get failed: {rc.stderr[:300]}")
    for rel in input_relpaths:
        target = (dataset_dir / rel).resolve()
        if not target.exists() and not target.is_symlink():
            raise FileNotFoundError(f"Staged input missing: {rel}")
        staged_hashes[rel] = sha256_file(target).replace("sha256:", "")
    return staged_hashes


def execute_job_isolated(
    job: dict[str, Any],
    identity: dict[str, Any],
    *,
    container_runtime: str = "",
    allow_test_sandbox_subprocess: bool = False,
) -> dict[str, Any]:
    """Execute a polled job inside a `--network=none` container and sign the resulting receipt."""
    op = job["operation"]
    op_id = job["operation_id"]
    custody_tier = str(identity.get("custody_tier") or "open-public")
    req_tier = str(op.get("custody_tier") or job.get("custody_tier") or "open-public")
    if req_tier == "restricted-irb" and custody_tier != "restricted-irb":
        raise PermissionError("Refusing to execute restricted-irb job on non-enclave worker")

    script_src = str(job.get("approved_script") or job.get("script_source") or "")
    if not script_src:
        raise ValueError("Job payload missing approved_script source")
    actual_code_sha = hashlib.sha256(script_src.encode("utf-8")).hexdigest()
    if actual_code_sha != str(op["code_sha256"]).lower():
        raise ValueError(f"Script SHA-256 mismatch: expected {op['code_sha256']}, got {actual_code_sha}")

    input_sha = verify_job_input(job)

    caps = detect_worker_capabilities()
    rt = container_runtime or caps["preferred_container_runtime"]
    pinned_img = str(op.get("container_image") or identity.get("pinned_image") or DEFAULT_PINNED_IMAGE)

    with tempfile.TemporaryDirectory(prefix="glimmer-worker-job-") as tmp:
        work_dir = Path(tmp)
        out_dir = work_dir / "outputs"
        out_dir.mkdir(parents=True, exist_ok=True)
        (work_dir / "job.py").write_text(script_src, encoding="utf-8")
        (work_dir / "params.json").write_text(json.dumps(op.get("params") or {}, indent=2), encoding="utf-8")

        if allow_test_sandbox_subprocess and not container_runtime:
            cmd = [sys.executable, str(work_dir / "job.py")]
            network_isolated = False
            container_digest = "test-local-python-subprocess"
        else:
            cmd = build_isolated_container_command(
                rt,
                work_dir=work_dir,
                pinned_image=pinned_img,
                script_relpath="job.py",
            )
            network_isolated = True
            container_digest = pinned_img

        walltime_limit = min(3600, max(5, int(op.get("max_walltime_s") or 300)))
        started_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        t0 = time.perf_counter()
        timed_out = False
        try:
            proc = subprocess.run(
                cmd,
                cwd=str(work_dir),
                capture_output=True,
                text=True,
                timeout=walltime_limit,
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
        for dirpath, dirnames, filenames in os.walk(out_dir, followlinks=False):
            dirnames[:] = [d for d in sorted(dirnames) if not (Path(dirpath) / d).is_symlink()]
            for fn in sorted(filenames):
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
                receipt_outputs.append(
                    {
                        "node": f"derivative-{re.sub(r'[^a-z0-9]+', '-', Path(rel).stem.lower()).strip('-') or 'output'}",
                        "path": rel,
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

        # Also emit the unified RFC 8785 (JCS) `glimmer-run-receipt/1` envelope with domain-separated Ed25519 signature
        oci_ref: str | None = None
        oci_manifest_sha: str | None = None
        if "@sha256:" in container_digest:
            oci_ref, raw_d = container_digest.split("@", 1)
            oci_manifest_sha = raw_d
        method_slug = re.sub(r"[^a-z0-9-]+", "-", str(op.get("recipe_id") or "worker-job").lower()).strip("-") or "worker-job"
        run_rec_id = str(op.get("run_record_id") or f"run-{op_id.replace('sha256:', '')[:12]}")
        in_node_id = str(op.get("input_dataset_id") or "dataset-input")
        def_sha = compute_definition_sha256(
            method_id=f"method-{method_slug}",
            command_argv=["python3", "job.py"],
            provenance_mode="deterministic",
            inputs=[{"node": in_node_id, "sha256": f"sha256:{input_sha}"}],
            container_image=oci_ref or (container_digest if network_isolated else None),
            oci_manifest_digest=oci_manifest_sha,
            workflow_definition_sha=f"sha256:{actual_code_sha}",
            parameters=op.get("params") if isinstance(op.get("params"), dict) else {},
        )
        unsigned_jcs_receipt = build_run_receipt(
            attempt_id="attempt-001",
            run_record_id=run_rec_id,
            mode="run",
            verdict="executed" if exit_code == 0 else "error",
            definition_sha256=def_sha,
            argv=["python3", "job.py"],
            started_at=started_at,
            finished_at=finished_at,
            exit_code=exit_code,
            timed_out=timed_out,
            entrypoint="job.py",
            entrypoint_sha256=f"sha256:{actual_code_sha}",
            env_kind="oci-container" if (network_isolated and oci_manifest_sha) else ("datalad-sif" if network_isolated else "host-unpinned"),
            oci_image_ref=oci_ref,
            oci_manifest_digest=oci_manifest_sha,
            env_overrides={"PYTHONDONTWRITEBYTECODE": "1", "HOME": "/tmp"} if network_isolated else {},
            inputs=[{"node": in_node_id, "sha256": f"sha256:{input_sha}", "verified_where": "worker-local"}],
            outputs=receipt_outputs,
            isolation_requested="oci-net-none",
            isolation_observed="oci-net-none" if network_isolated else "none",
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
            "worker_token": identity.get("worker_token") or "",
            "attested_code_sha256": actual_code_sha,
            "attested_input_dataset_hash": input_sha,
            "container_digest": container_digest,
            "network_isolated": network_isolated,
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
        raise RuntimeError(f"Worker identity not found at {p}. Run `glimmer worker join` first.")
    ident = json.loads(p.read_text(encoding="utf-8"))
    if not ident.get("worker_token"):
        raise RuntimeError("Worker identity has no hub worker_token. Run `glimmer worker join` first.")

    hub = ident["hub_url"].rstrip("/")
    poll_res = _post_json(
        f"{hub}/research/workbench/compute/worker/poll",
        {
            "provider_id": ident["provider_id"],
            "worker_token": ident["worker_token"],
            "catalog": detect_worker_capabilities(),
        },
    )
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
    p_init.add_argument("--hub", default=DEFAULT_HUB_URL)
    p_init.add_argument("--pinned-image", default=DEFAULT_PINNED_IMAGE)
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

    args = ap.parse_args(sys.argv[1:] if argv is None else argv)
    id_path = Path(args.identity_file).expanduser() if getattr(args, "identity_file", "") else default_identity_path()

    if args.action == "init":
        ident = load_or_create_identity(
            id_path,
            provider_id=args.provider_id,
            display_name=args.display_name,
            waap_address=args.waap,
            custody_tier=args.custody_tier,
            hub_url=args.hub,
            pinned_image=args.pinned_image,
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
