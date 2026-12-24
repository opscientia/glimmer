#!/usr/bin/env python3
"""RFC 8785 (JCS) Canonical Serializer & Detached `glimmer-run-receipt/1` Engine.

Implements the unified execution receipt contract across local CLI runs (`glimmer run` /
`glimmer rerun`), DataLad / ReproNim container executions, and isolated federated workers
(`glimmer worker`):
  - Pure-stdlib RFC 8785 JSON Canonicalization Scheme (JCS):
      * ECMAScript Number::toString float formatting (`-0.0 -> "0"`, shortest round-trip
        significand, scientific threshold `1e-6` / `1e+21`) and IEEE-754 safe integer bounds.
      * UTF-16 code-unit object key ordering (`key.encode("utf-16-be")`).
      * Minimal RFC 8785 string escaping with raw UTF-8 literals for non-control Unicode.
  - Domain-separated detached Ed25519 signatures over:
      `"glimmer-run-receipt/1\\n" + JCS(receipt_without_signatures_or_assurance)`
  - Verifier-assigned `assurance` kept outside the worker-signed payload.
  - Content-addressed detached storage at `<rokb>/_receipts/<64-hex>.json`, referenced
    from `run-record.attempts[]` via slim `kebab-case` pointers.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
from pathlib import Path
import platform
import re
import tempfile
from typing import Any

RECEIPT_SCHEMA = "glimmer-run-receipt/1"
SIGNATURE_DOMAIN_PREFIX = b"glimmer-run-receipt/1\n"
MAX_SAFE_INT = (1 << 53) - 1
_SHA256_PREFIXED_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
_HEX128_RE = re.compile(r"^[0-9a-f]{128}$")
_GIT_OID_RE = re.compile(r"^[0-9a-f]{40}$")


# ─────────────────────────────────────────────────────────────────────────────
# Pure-Stdlib RFC 8785 JSON Canonicalization Scheme (JCS)
# ─────────────────────────────────────────────────────────────────────────────
def _check_no_surrogates(s: str) -> None:
    for ch in s:
        cp = ord(ch)
        if 0xD800 <= cp <= 0xDFFF:
            raise ValueError("Lone UTF-16 surrogate code point is invalid in RFC 8785 JCS")


def _jcs_escape_str(s: str) -> str:
    _check_no_surrogates(s)
    out = ['"']
    for ch in s:
        cp = ord(ch)
        if ch == '"':
            out.append('\\"')
        elif ch == "\\":
            out.append("\\\\")
        elif cp == 0x08:
            out.append("\\b")
        elif cp == 0x09:
            out.append("\\t")
        elif cp == 0x0A:
            out.append("\\n")
        elif cp == 0x0C:
            out.append("\\f")
        elif cp == 0x0D:
            out.append("\\r")
        elif cp < 0x20:
            out.append(f"\\u{cp:04x}")
        else:
            out.append(ch)
    out.append('"')
    return "".join(out)


def _jcs_format_float(val: float) -> str:
    if not math.isfinite(val):
        raise ValueError("Non-finite float (NaN/Infinity) is invalid in RFC 8785 JCS")
    if val == 0.0:
        return "0"
    neg = val < 0.0
    av = -val if neg else val
    # Python 3 `repr(float)` uses David Gay's shortest round-trip dtoa digits.
    raw = repr(av).lower()
    if "e" in raw:
        mant, exp_s = raw.split("e", 1)
        exp10 = int(exp_s)
    else:
        mant, exp10 = raw, 0
    if "." in mant:
        int_part, frac_part = mant.split(".", 1)
        digits = (int_part + frac_part).lstrip("0")
        # value = int(digits) * 10^(exp10 - len(frac_part))
        scale = exp10 - len(frac_part)
    else:
        digits = mant.lstrip("0")
        scale = exp10
    digits = digits.rstrip("0") or "0"
    k = len(digits)
    # ECMAScript Number::toString (§7.1.12.1): av = int(digits) * 10^(n - k) => n = scale + k
    n = scale + k
    # Correct scale when rstrip("0") removed trailing zeros from integer part
    raw_no_dot = (int_part + frac_part) if "." in mant else mant
    raw_stripped = raw_no_dot.lstrip("0")
    trailing_zeros = len(raw_stripped) - len(raw_stripped.rstrip("0"))
    n += trailing_zeros

    if k <= n <= 21:
        body = digits + ("0" * (n - k))
    elif 0 < n <= 21:
        body = digits[:n] + "." + digits[n:]
    elif -6 < n <= 0:
        body = "0." + ("0" * (-n)) + digits
    else:
        sig = digits[0] if k == 1 else (digits[0] + "." + digits[1:])
        exp_val = n - 1
        sign_ch = "+" if exp_val >= 0 else "-"
        body = f"{sig}e{sign_ch}{abs(exp_val)}"
    return ("-" + body) if neg else body


def jcs_dumps(value: Any) -> str:
    """Serialize *value* to an RFC 8785 (JCS) canonical JSON string."""
    if value is None:
        return "null"
    if value is True:
        return "true"
    if value is False:
        return "false"
    if isinstance(value, int):
        if abs(value) > MAX_SAFE_INT:
            raise ValueError(f"Integer {value} exceeds IEEE-754 safe integer bound ({MAX_SAFE_INT}) for JCS")
        return str(value)
    if isinstance(value, float):
        return _jcs_format_float(value)
    if isinstance(value, str):
        return _jcs_escape_str(value)
    if isinstance(value, (list, tuple)):
        return "[" + ",".join(jcs_dumps(item) for item in value) + "]"
    if isinstance(value, dict):
        items: list[tuple[bytes, str, Any]] = []
        for k, v in value.items():
            if not isinstance(k, str):
                raise TypeError(f"JCS object key must be str, got {type(k).__name__}")
            _check_no_surrogates(k)
            items.append((k.encode("utf-16-be"), k, v))
        items.sort(key=lambda t: t[0])
        return "{" + ",".join(f"{_jcs_escape_str(k)}:{jcs_dumps(v)}" for _, k, v in items) + "}"
    raise TypeError(f"Unsupported type for RFC 8785 JCS serialization: {type(value).__name__}")


def jcs_bytes(value: Any) -> bytes:
    """Serialize *value* to UTF-8 RFC 8785 (JCS) canonical bytes."""
    return jcs_dumps(value).encode("utf-8")


# ─────────────────────────────────────────────────────────────────────────────
# `glimmer-run-receipt/1` Construction, Signing, Verification & Detached Storage
# ─────────────────────────────────────────────────────────────────────────────
def normalize_sha256(digest: str | None) -> str | None:
    if digest is None:
        return None
    s = str(digest).strip().lower()
    if not s:
        return None
    if s.startswith("sha256:"):
        s = s[7:]
    if not _HEX64_RE.fullmatch(s):
        raise ValueError(f"Invalid SHA-256 digest: {digest!r}")
    return f"sha256:{s}"


def compute_env_overrides_sha256(overrides: dict[str, str] | None = None) -> str:
    """Hash ONLY explicit runner/recipe environment overrides (never ambient os.environ secrets)."""
    clean = {str(k): str(v) for k, v in (overrides or {}).items()}
    return "sha256:" + hashlib.sha256(jcs_bytes(clean)).hexdigest()


def compute_definition_sha256(
    *,
    method_id: str,
    command_argv: list[str],
    provenance_mode: str,
    inputs: list[dict[str, Any]],
    container_image: str | None = None,
    oci_manifest_digest: str | None = None,
    sif_sha256: str | None = None,
    workflow_definition_sha: str | None = None,
    code_commit: str | None = None,
    parameters: dict[str, Any] | None = None,
) -> str:
    """Deterministic SHA-256 over the immutable run definition (excluding volatile timestamps/attempts)."""
    norm_inputs = sorted(
        [
            {
                "node": str(p.get("node") or ""),
                "sha256": normalize_sha256(p.get("sha256")) if p.get("sha256") else None,
                "annex_key": str(p.get("datalad-annex-key") or p.get("annex_key") or "") or None,
                "dataset_commit": str(p.get("datalad-commit-sha") or p.get("dataset_commit") or "").lower() or None,
            }
            for p in (inputs or [])
            if isinstance(p, dict)
        ],
        key=lambda x: (x["node"], x["sha256"] or "", x["annex_key"] or ""),
    )
    payload = {
        "method": str(method_id or ""),
        "argv": [str(a) for a in (command_argv or [])],
        "provenance_mode": str(provenance_mode or "deterministic"),
        "inputs": norm_inputs,
        "container_image": str(container_image or "") or None,
        "oci_manifest_digest": normalize_sha256(oci_manifest_digest),
        "sif_sha256": normalize_sha256(sif_sha256),
        "workflow_definition_sha": normalize_sha256(workflow_definition_sha),
        "code_commit": str(code_commit or "").strip().lower() or None,
        "parameters": parameters if isinstance(parameters, dict) else {},
    }
    return "sha256:" + hashlib.sha256(jcs_bytes(payload)).hexdigest()


def receipt_unsigned_body(receipt: dict[str, Any]) -> dict[str, Any]:
    """Return the canonical unsigned body (excluding `signatures` and verifier-assigned `assurance`)."""
    return {k: v for k, v in receipt.items() if k not in ("signatures", "assurance")}


def compute_receipt_sha256(receipt: dict[str, Any]) -> str:
    """Content address of a `glimmer-run-receipt/1` over its JCS-serialized unsigned body."""
    return "sha256:" + hashlib.sha256(jcs_bytes(receipt_unsigned_body(receipt))).hexdigest()


def receipt_signing_message(receipt: dict[str, Any]) -> bytes:
    """Domain-separated signing payload (`"glimmer-run-receipt/1\\n" + JCS(unsigned_body)`)."""
    return SIGNATURE_DOMAIN_PREFIX + jcs_bytes(receipt_unsigned_body(receipt))


def build_run_receipt(
    *,
    attempt_id: str,
    run_record_id: str,
    mode: str,
    verdict: str,
    definition_sha256: str,
    argv: list[str],
    started_at: str,
    finished_at: str,
    exit_code: int | None,
    timed_out: bool = False,
    code_repo: str | None = None,
    code_commit: str | None = None,
    entrypoint: str | None = None,
    entrypoint_sha256: str | None = None,
    code_dirty: bool | None = None,
    env_kind: str = "host-unpinned",
    oci_image_ref: str | None = None,
    oci_manifest_digest: str | None = None,
    sif_sha256: str | None = None,
    sif_annex_key: str | None = None,
    datalad_container_name: str | None = None,
    datalad_run_commit: str | None = None,
    recipe_sha256: str | None = None,
    lock_sha256: str | None = None,
    env_overrides: dict[str, str] | None = None,
    platform_tag: str | None = None,
    inputs: list[dict[str, Any]] | None = None,
    outputs: list[dict[str, Any]] | None = None,
    isolation_requested: str = "none",
    isolation_observed: str = "none",
    resources_collector: str = "none",
    wall_ms: int | None = None,
    cpu_ms: int | None = None,
    peak_rss_bytes: int | None = None,
    external_aex: dict[str, Any] | None = None,
    signatures: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    """Construct a schema-valid `glimmer-run-receipt/1` dictionary ready for JCS serialization."""
    plat = platform_tag or f"{platform.system().lower()}/{platform.machine().lower()}"
    norm_in = []
    for pin in inputs or []:
        if not isinstance(pin, dict):
            continue
        raw_sha = pin.get("sha256") or pin.get("observed-hash")
        norm_in.append(
            {
                "node": str(pin.get("node") or ""),
                "sha256": normalize_sha256(raw_sha) if raw_sha else None,
                "annex_key": str(pin.get("annex_key") or pin.get("datalad-annex-key") or "") or None,
                "dataset_commit": str(pin.get("dataset_commit") or pin.get("datalad-commit-sha") or "").lower() or None,
                "verified_where": str(pin.get("verified_where") or "local"),
            }
        )
    norm_out = []
    for out in outputs or []:
        if not isinstance(out, dict):
            continue
        raw_sha = out.get("raw_sha256") or out.get("raw-hash")
        prod_sha = out.get("normalized_sha256") or out.get("produced-hash") or raw_sha
        b_val = out.get("bytes")
        norm_out.append(
            {
                "node": str(out.get("node") or ""),
                "path": str(out.get("path") or out.get("output-path") or ""),
                "raw_sha256": normalize_sha256(raw_sha) if raw_sha else None,
                "normalized_sha256": normalize_sha256(prod_sha) if prod_sha else None,
                "normalization": str(out.get("normalization") or "none"),
                "bytes": int(b_val) if isinstance(b_val, int) and not isinstance(b_val, bool) else None,
            }
        )

    rec: dict[str, Any] = {
        "schema": RECEIPT_SCHEMA,
        "attempt_id": str(attempt_id),
        "run_record_id": str(run_record_id),
        "mode": str(mode),
        "verdict": str(verdict),
        "definition_sha256": normalize_sha256(definition_sha256) or "",
        "code": {
            "repo": str(code_repo) if code_repo else None,
            "commit": str(code_commit).strip().lower() if code_commit else None,
            "entrypoint": str(entrypoint) if entrypoint else None,
            "entrypoint_sha256": normalize_sha256(entrypoint_sha256),
            "dirty": bool(code_dirty) if code_dirty is not None else None,
        },
        "environment": {
            "kind": str(env_kind),
            "oci_image_ref": str(oci_image_ref) if oci_image_ref else None,
            "oci_manifest_digest": normalize_sha256(oci_manifest_digest),
            "sif_sha256": normalize_sha256(sif_sha256),
            "sif_annex_key": str(sif_annex_key) if sif_annex_key else None,
            "datalad_container_name": str(datalad_container_name) if datalad_container_name else None,
            "datalad_run_commit": str(datalad_run_commit).strip().lower() if datalad_run_commit else None,
            "recipe_sha256": normalize_sha256(recipe_sha256),
            "lock_sha256": normalize_sha256(lock_sha256),
            "env_vars_sha256": compute_env_overrides_sha256(env_overrides),
            "platform": plat,
        },
        "inputs": norm_in,
        "outputs": norm_out,
        "execution": {
            "argv": [str(a) for a in argv],
            "started_at": str(started_at),
            "finished_at": str(finished_at),
            "exit_code": int(exit_code) if (exit_code is not None and not isinstance(exit_code, bool)) else None,
            "timed_out": bool(timed_out),
            "isolation": {
                "requested": str(isolation_requested),
                "observed": str(isolation_observed),
            },
        },
        "resources": {
            "collector": str(resources_collector),
            "wall_ms": int(wall_ms) if (wall_ms is not None and not isinstance(wall_ms, bool)) else None,
            "cpu_ms": int(cpu_ms) if (cpu_ms is not None and not isinstance(cpu_ms, bool)) else None,
            "peak_rss_bytes": int(peak_rss_bytes) if (peak_rss_bytes is not None and not isinstance(peak_rss_bytes, bool)) else None,
        },
        "signatures": list(signatures or []),
    }
    if external_aex:
        rec["external"] = {"aex": dict(external_aex)}
    return rec


def sign_receipt_ed25519(seed_hex: str, receipt: dict[str, Any]) -> dict[str, Any]:
    """Append a domain-separated RFC 8032 Ed25519 signature to a copy of *receipt*."""
    from glimmer.tools.worker import ed25519_pubkey, ed25519_sign

    seed = bytes.fromhex(seed_hex.strip())
    pub_hex = ed25519_pubkey(seed).hex()
    sig_hex = ed25519_sign(seed, receipt_signing_message(receipt)).hex()
    out = dict(receipt_unsigned_body(receipt))
    sigs = [dict(s) for s in (receipt.get("signatures") or []) if isinstance(s, dict)]
    sigs.append({"key_id": f"ed25519:{pub_hex}", "sig": sig_hex})
    out["signatures"] = sigs
    return out


def verify_receipt(
    receipt: dict[str, Any],
    *,
    expected_pubkey_hex: str = "",
    require_signature: bool = False,
) -> dict[str, Any]:
    """Validate `glimmer-run-receipt/1` structure, JCS serializability, and detached Ed25519 signatures."""
    from glimmer.tools.worker import ed25519_verify

    errors: list[str] = []
    if not isinstance(receipt, dict):
        return {"valid": False, "receipt_sha256": "", "verified_signers": [], "assurance": "invalid", "errors": ["receipt must be an object"]}
    if receipt.get("schema") != RECEIPT_SCHEMA:
        errors.append(f"unsupported schema {receipt.get('schema')!r}; expected {RECEIPT_SCHEMA!r}")
    if "assurance" in receipt:
        errors.append("`assurance` is verifier-assigned and must not appear inside a stored/signed receipt payload")

    for req_str in ("attempt_id", "run_record_id", "mode", "verdict", "definition_sha256"):
        val = receipt.get(req_str)
        if not isinstance(val, str) or not val.strip():
            errors.append(f"missing or empty `{req_str}`")
    if isinstance(receipt.get("definition_sha256"), str) and not _SHA256_PREFIXED_RE.fullmatch(receipt["definition_sha256"]):
        errors.append("`definition_sha256` must match `sha256:<64-lowercase-hex>`")

    for section in ("code", "environment", "execution", "resources"):
        if not isinstance(receipt.get(section), dict):
            errors.append(f"`{section}` must be an object")
    for list_sec in ("inputs", "outputs"):
        if not isinstance(receipt.get(list_sec), list):
            errors.append(f"`{list_sec}` must be a list")

    env = receipt.get("environment") if isinstance(receipt.get("environment"), dict) else {}
    if env.get("kind") not in ("oci-container", "datalad-sif", "host-sandbox", "host-unpinned"):
        errors.append(f"invalid `environment.kind`: {env.get('kind')!r}")
    for sha_key in ("oci_manifest_digest", "sif_sha256", "recipe_sha256", "lock_sha256", "env_vars_sha256"):
        sv = env.get(sha_key)
        if sv is not None and (not isinstance(sv, str) or not _SHA256_PREFIXED_RE.fullmatch(sv)):
            errors.append(f"`environment.{sha_key}` must be null or `sha256:<64-lowercase-hex>`")
    if env.get("datalad_run_commit") is not None and (
        not isinstance(env["datalad_run_commit"], str) or not _GIT_OID_RE.fullmatch(env["datalad_run_commit"])
    ):
        errors.append("`environment.datalad_run_commit` must be null or 40-hex Git OID")

    code = receipt.get("code") if isinstance(receipt.get("code"), dict) else {}
    if code.get("commit") is not None and (not isinstance(code["commit"], str) or not _GIT_OID_RE.fullmatch(code["commit"])):
        errors.append("`code.commit` must be null or 40-hex Git OID")
    if code.get("entrypoint_sha256") is not None and (
        not isinstance(code["entrypoint_sha256"], str) or not _SHA256_PREFIXED_RE.fullmatch(code["entrypoint_sha256"])
    ):
        errors.append("`code.entrypoint_sha256` must be null or `sha256:<64-lowercase-hex>`")

    res = receipt.get("resources") if isinstance(receipt.get("resources"), dict) else {}
    for int_key in ("wall_ms", "cpu_ms", "peak_rss_bytes"):
        iv = res.get(int_key)
        if iv is not None and (isinstance(iv, bool) or not isinstance(iv, int) or iv < 0):
            errors.append(f"`resources.{int_key}` must be null or a non-negative integer")

    try:
        r_sha = compute_receipt_sha256(receipt)
        msg = receipt_signing_message(receipt)
    except (TypeError, ValueError) as exc:
        return {"valid": False, "receipt_sha256": "", "verified_signers": [], "assurance": "invalid", "errors": [*errors, f"JCS error: {exc}"]}

    sigs = receipt.get("signatures")
    verified_signers: list[str] = []
    if sigs is not None and not isinstance(sigs, list):
        errors.append("`signatures` must be a list")
    else:
        for idx, s in enumerate(sigs or []):
            if not isinstance(s, dict):
                errors.append(f"signatures[{idx}] must be an object")
                continue
            kid = str(s.get("key_id") or "")
            sig_hex = str(s.get("sig") or "").lower()
            if not kid.startswith("ed25519:") or not _HEX64_RE.fullmatch(kid[8:].lower()):
                errors.append(f"signatures[{idx}].key_id must be `ed25519:<64-hex>`")
                continue
            if not _HEX128_RE.fullmatch(sig_hex):
                errors.append(f"signatures[{idx}].sig must be 128-hex Ed25519 signature")
                continue
            pub_hex = kid[8:].lower()
            if not ed25519_verify(bytes.fromhex(pub_hex), msg, bytes.fromhex(sig_hex)):
                errors.append(f"signatures[{idx}] failed Ed25519 verification for {kid}")
                continue
            verified_signers.append(pub_hex)

    if expected_pubkey_hex and expected_pubkey_hex.strip().lower() not in verified_signers:
        errors.append(f"missing verified signature from expected pubkey {expected_pubkey_hex.strip().lower()}")
    if require_signature and not verified_signers:
        errors.append("at least one valid Ed25519 signature is required")

    unique_signers = sorted(set(verified_signers))
    assurance = (
        "invalid"
        if errors
        else ("quorum-2of2" if len(unique_signers) >= 2 else ("worker-signed" if unique_signers else "reported"))
    )
    return {
        "valid": len(errors) == 0,
        "receipt_sha256": r_sha,
        "verified_signers": unique_signers,
        "assurance": assurance,
        "errors": errors,
    }


def write_detached_receipt(rokb_dir: Path, receipt: dict[str, Any]) -> tuple[str, str, Path]:
    """Write canonical JCS receipt to `<rokb_dir>/_receipts/<64-hex>.json` (immutable, atomic)."""
    ver = verify_receipt(receipt)
    if not ver["valid"]:
        raise ValueError(f"Refusing to write invalid glimmer-run-receipt/1: {'; '.join(ver['errors'])}")
    r_sha = ver["receipt_sha256"]
    hex64 = r_sha.split(":", 1)[1]
    rec_dir = Path(rokb_dir) / "_receipts"
    rec_dir.mkdir(parents=True, exist_ok=True)
    rel_path = f"_receipts/{hex64}.json"
    dst = rec_dir / f"{hex64}.json"
    canonical = jcs_bytes(receipt) + b"\n"
    if dst.is_file():
        existing = dst.read_bytes()
        if existing != canonical:
            existing_obj = json.loads(existing.decode("utf-8"))
            if compute_receipt_sha256(existing_obj) != r_sha:
                raise RuntimeError(f"Receipt hash collision or corrupted file at {dst}")
        return r_sha, rel_path, dst
    fd, tmp_name = tempfile.mkstemp(prefix=f".{hex64}.", suffix=".tmp", dir=str(rec_dir))
    try:
        os.write(fd, canonical)
        os.close(fd)
        fd = -1
        os.replace(tmp_name, dst)
    finally:
        if fd >= 0:
            os.close(fd)
        if os.path.exists(tmp_name):
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
    return r_sha, rel_path, dst
