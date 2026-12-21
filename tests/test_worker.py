"""Tests for `glimmer worker` federated compute CLI, RFC 8032 Ed25519 signing, and container isolation."""

from __future__ import annotations

import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import stat
import tempfile
import threading
import unittest

from glimmer.tools.worker import (
    DEFAULT_PINNED_IMAGE,
    build_isolated_container_command,
    ed25519_pubkey,
    ed25519_sign,
    ed25519_verify,
    enroll_worker,
    execute_job_isolated,
    hash_directory,
    load_or_create_identity,
    run_worker_cycle,
    sign_worker_receipt,
    verify_job_input,
    verify_worker_receipt,
)


def _no_data_input() -> dict:
    """Input fields the hub sends when a job pins no dataset."""
    return {
        "project": "p",
        "input_dataset_id": "none",
        "input_dataset_hash": hashlib.sha256(b"p:none").hexdigest(),
    }


class TestWorkerCryptoAndIsolation(unittest.TestCase):
    def test_rfc8032_official_test_vectors(self) -> None:
        # RFC 8032 Section 7.1 TEST 1 (empty message)
        sk1 = bytes.fromhex("9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60")
        pk1_exp = bytes.fromhex("d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a")
        sig1_exp = bytes.fromhex(
            "e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e06522490155"
            "5fb8821590a33bacc61e39701cf9b46bd25bf5f0595bbe24655141438e7a100b"
        )
        self.assertEqual(ed25519_pubkey(sk1), pk1_exp)
        self.assertEqual(ed25519_sign(sk1, b""), sig1_exp)
        self.assertTrue(ed25519_verify(pk1_exp, b"", sig1_exp))
        self.assertFalse(ed25519_verify(pk1_exp, b"tampered", sig1_exp))

        # RFC 8032 Section 7.1 TEST 2 (1-byte message 0x72)
        sk2 = bytes.fromhex("4ccd089b28ff96da9db6c346ec114e0f5b8a319f35aba624da8cf6ed4fb8a6fb")
        pk2_exp = bytes.fromhex("3d4017c3e843895a92b70aa74d1b7ebc9c982ccf2ec4968cc0cd55f12af4660c")
        sig2_exp = bytes.fromhex(
            "92a009a9f0d4cab8720e820b5f642540a2b27b5416503f8fb3762223ebdb69da"
            "085ac1e43e15996e458f3613d0f11d8c387b2eaeb4302aeeb00d291612bb0c00"
        )
        self.assertEqual(ed25519_pubkey(sk2), pk2_exp)
        self.assertEqual(ed25519_sign(sk2, b"\x72"), sig2_exp)
        self.assertTrue(ed25519_verify(pk2_exp, b"\x72", sig2_exp))

    def test_identity_permissions_and_waap_validation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            id_p = Path(tmp) / "glimmer" / "worker_identity.json"
            with self.assertRaises(ValueError):
                load_or_create_identity(id_p, waap_address="not-an-evm-address")

            waap = "0x3948a2b1c4d5e6f708192a3b4c5d6e7f8091a2b3"
            ident = load_or_create_identity(id_p, provider_id="lab-node-01", waap_address=waap)
            self.assertEqual(ident["provider_id"], "lab-node-01")
            self.assertEqual(ident["waap_evm_address"], waap)
            mode = stat.S_IMODE(os.stat(id_p).st_mode)
            self.assertEqual(mode, 0o600)

            env = {
                "operation_id": "sha256:" + "a" * 64,
                "provider_id": "lab-node-01",
                "custody_tier": "open-public",
                "code_sha256": "b" * 64,
                "input_dataset_hash": "c" * 64,
                "output_bundle_sha256": "d" * 64,
                "container_digest": DEFAULT_PINNED_IMAGE,
                "network_isolated": True,
                "exit_code": 0,
                "waap_evm_address": waap,
            }
            sig = sign_worker_receipt(ident["ed25519_seed_hex"], env)
            self.assertTrue(verify_worker_receipt(sig, env, expected_pubkey_hex=ident["ed25519_pubkey_hex"]))
            env_bad = {**env, "output_bundle_sha256": "e" * 64}
            self.assertFalse(verify_worker_receipt(sig, env_bad, expected_pubkey_hex=ident["ed25519_pubkey_hex"]))

    def test_container_isolation_flags_and_fail_closed_digest_pinning(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            wd = Path(tmp)
            # Refuses unpinned floating Docker tag
            with self.assertRaises(ValueError):
                build_isolated_container_command("docker", work_dir=wd, pinned_image="python:3.12-slim")

            # Refuses bare-host / empty runtime
            with self.assertRaises(RuntimeError):
                build_isolated_container_command("", work_dir=wd, pinned_image=DEFAULT_PINNED_IMAGE)

            d_cmd = build_isolated_container_command("docker", work_dir=wd, pinned_image=DEFAULT_PINNED_IMAGE)
            self.assertIn("--network=none", d_cmd)
            self.assertIn("--read-only", d_cmd)
            self.assertIn("--cap-drop=ALL", d_cmd)
            self.assertIn("--security-opt=no-new-privileges", d_cmd)
            self.assertFalse(any(":/data" in part for part in d_cmd))
            for rt in ("docker", "apptainer"):
                cmd = build_isolated_container_command(
                    rt, work_dir=wd, pinned_image=DEFAULT_PINNED_IMAGE, dataset_dir=wd
                )
                self.assertIn(f"{wd.resolve()}:/data:ro", cmd)

            a_cmd = build_isolated_container_command("apptainer", work_dir=wd, pinned_image="/opt/containers/neuro.sif")
            self.assertIn("--containall", a_cmd)
            self.assertIn("--network=none", a_cmd)

    def test_input_hash_is_computed_locally_and_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp) / "cohort"
            data_dir.mkdir()
            (data_dir / "a.csv").write_text("x\n1\n", encoding="utf-8")
            good = hash_directory(data_dir)
            ident = {"datasets": {"cohort-v1": str(data_dir)}}

            def job(ds_id: str, sha: str) -> dict:
                return {"operation": {"project": "p", "input_dataset_id": ds_id, "input_dataset_hash": sha}}

            self.assertEqual(verify_job_input(job("cohort-v1", good), ident), (good, data_dir))
            with self.assertRaisesRegex(ValueError, "mismatch"):
                verify_job_input(job("cohort-v1", "5" * 64), ident)
            with self.assertRaisesRegex(ValueError, "not registered"):
                verify_job_input(job("other", good), ident)

            # Changed bytes and un-fetched annex links are both refused.
            (data_dir / "a.csv").write_text("x\n2\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "mismatch"):
                verify_job_input(job("cohort-v1", good), ident)
            (data_dir / "b.nii.gz").symlink_to("../.git/annex/objects/missing")
            with self.assertRaises(FileNotFoundError):
                hash_directory(data_dir)

            # The hub's explicit "no pinned data" placeholder is accepted, with nothing mounted.
            sha = _no_data_input()["input_dataset_hash"]
            self.assertEqual(verify_job_input(job("none", sha), {}), (sha, None))

    def test_custody_firewall_and_pii_blocking_plus_end_to_end_http_cycle(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            id_p = Path(tmp) / "worker_identity.json"
            ident = load_or_create_identity(
                id_p,
                provider_id="volunteer-node-7",
                waap_address="0x1111222233334444555566667777888899990000",
                custody_tier="open-public",
            )

            # 1. Open-public worker MUST refuse restricted-irb job
            irb_script = "print('ok')\n"
            irb_job = {
                "operation_id": "sha256:" + "1" * 64,
                "approved_script": irb_script,
                "operation": {
                    "custody_tier": "restricted-irb",
                    "code_sha256": hashlib.sha256(irb_script.encode()).hexdigest(),
                    "input_dataset_hash": "2" * 64,
                },
            }
            with self.assertRaises(PermissionError):
                execute_job_isolated(irb_job, ident, allow_test_sandbox_subprocess=True)

            # 2. Local PII firewall blocks raw sub-* IDs before upload
            leaky_script = "print('leaked participant sub-151031 in stdout')\n"
            leaky_job = {
                "operation_id": "sha256:" + "3" * 64,
                "approved_script": leaky_script,
                "operation": {
                    "custody_tier": "open-public",
                    "code_sha256": hashlib.sha256(leaky_script.encode()).hexdigest(),
                    **_no_data_input(),
                },
            }
            with self.assertRaises(RuntimeError):
                execute_job_isolated(leaky_job, ident, allow_test_sandbox_subprocess=True)

            # 3. Full HTTP hub enroll -> poll -> execute -> signed-receipt complete round-trip
            clean_script = (
                "import json, pathlib\n"
                "out = pathlib.Path('outputs')\n"
                "out.mkdir(exist_ok=True)\n"
                "(out / 'metrics.json').write_text(json.dumps({'r2': 0.825, 'n_subjects': 163}))\n"
            )
            code_sha = hashlib.sha256(clean_script.encode()).hexdigest()
            data_dir = Path(tmp) / "cohort"
            data_dir.mkdir()
            (data_dir / "features.csv").write_text("id,x\n1,2\n", encoding="utf-8")
            in_sha = hash_directory(data_dir)
            op_id = "sha256:" + "6" * 64

            hub_state: dict[str, object] = {"enrolled": None, "completed": None}

            class _MockHubHandler(BaseHTTPRequestHandler):
                def log_message(self, format, *args):  # noqa: A002
                    return

                def do_POST(self):  # noqa: N802
                    ln = int(self.headers.get("Content-Length") or "0")
                    body = json.loads(self.rfile.read(ln).decode("utf-8"))
                    if self.path.endswith("/compute/worker/enroll"):
                        hub_state["enrolled"] = body
                        resp = {
                            "ok": True,
                            "provider_id": body["provider_id"],
                            "worker_token": "glw_test_token_123",
                            "allowed_projects": ["open-neural-commons"],
                        }
                    elif self.path.endswith("/compute/worker/poll"):
                        resp = {
                            "ok": True,
                            "job": {
                                "operation_id": op_id,
                                "project": "open-neural-commons",
                                "approved_script": clean_script,
                                "operation": {
                                    "custody_tier": "open-public",
                                    "code_sha256": code_sha,
                                    "input_dataset_id": "cohort-v1",
                                    "input_dataset_hash": in_sha,
                                    "max_walltime_s": 30,
                                },
                            },
                        }
                    elif self.path.endswith("/compute/worker/complete"):
                        hub_state["completed"] = body
                        resp = {
                            "ok": True,
                            "status": "completed",
                            "quorum_status": "awaiting_2_of_2_peer",
                            "aex_points_awarded": 25,
                            "receipt": {"operation_id": op_id, "verified": True},
                        }
                    else:
                        resp = {"ok": False}
                    raw = json.dumps(resp).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(raw)))
                    self.end_headers()
                    self.wfile.write(raw)

            srv = ThreadingHTTPServer(("127.0.0.1", 0), _MockHubHandler)
            port = srv.server_address[1]
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            try:
                enr = enroll_worker(
                    id_p,
                    hub_url=f"http://127.0.0.1:{port}",
                    provider_id="volunteer-node-7",
                    waap_address="0x1111222233334444555566667777888899990000",
                    datasets={"cohort-v1": str(data_dir)},
                )
                self.assertTrue(enr["ok"])
                cyc = run_worker_cycle(id_p, allow_test_sandbox_subprocess=True)
                self.assertTrue(cyc["ok"])
                self.assertEqual(cyc["aex_points_awarded"], 25)
                comp = hub_state["completed"]
                assert isinstance(comp, dict)
                self.assertEqual(comp["attested_input_dataset_hash"], in_sha)
                self.assertTrue(
                    verify_worker_receipt(
                        str(comp["worker_signature"]),
                        {
                            "operation_id": comp["operation_id"],
                            "provider_id": comp["provider_id"],
                            "custody_tier": comp["custody_tier"],
                            "code_sha256": comp["attested_code_sha256"],
                            "input_dataset_hash": comp["attested_input_dataset_hash"],
                            "output_bundle_sha256": comp["output_bundle_sha256"],
                            "container_digest": comp["container_digest"],
                            "network_isolated": comp["network_isolated"],
                            "exit_code": comp["exit_code"],
                            "waap_evm_address": comp["waap_evm_address"],
                        },
                        expected_pubkey_hex=ident["ed25519_pubkey_hex"],
                    )
                )
            finally:
                srv.shutdown()
                srv.server_close()


if __name__ == "__main__":
    unittest.main()
