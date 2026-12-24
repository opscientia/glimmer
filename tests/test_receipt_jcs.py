"""End-to-end tests for RFC 8785 JCS, detached `glimmer-run-receipt/1`, failed-attempt persistence,
DataLad `--duct` telemetry, and `glimmer worker` `O_NOFOLLOW` symlink / PII defenses."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from glimmer.tools import lint, receipt, run as runner, sync as gsync, validate as gval, worker


class TestRfc8785JcsAndDetachedRunReceipts(unittest.TestCase):
    def test_jcs_matches_ecmascript_floats_surrogate_key_order_and_rejects_invalid_values(self) -> None:
        cases = [
            (0.0, "0"),
            (-0.0, "0"),
            (1.0, "1"),
            (-1.0, "-1"),
            (100.0, "100"),
            (12.34, "12.34"),
            (4.50, "4.5"),
            (2e-3, "0.002"),
            (1e-6, "0.000001"),
            (1e-7, "1e-7"),
            (1e20, "100000000000000000000"),
            (1e21, "1e+21"),
            (1e30, "1e+30"),
            (333333333.33333329, "333333333.3333333"),
            (9007199254740991, "9007199254740991"),
            (-9007199254740991, "-9007199254740991"),
        ]
        for val, exp in cases:
            self.assertEqual(receipt.jcs_dumps(val), exp, f"Failed on {val!r}")

        if shutil.which("node"):
            floats = [0.1, 0.2, 0.1 + 0.2, 5e-324, 1.7976931348623157e308, 0.000000000000000000000000001]
            node_json = subprocess.check_output(
                ["node", "-e", f"console.log(JSON.stringify({json.dumps(floats)}.map(x=>JSON.stringify(x))))"],
                text=True,
            )
            for f, exp in zip(floats, json.loads(node_json)):
                self.assertEqual(receipt.jcs_dumps(f), exp)

        # RFC 8785 §3.2.3 UTF-16BE key sort: U+10000 (D800 DC00) MUST precede U+E000 (E000)!
        s_obj = {"\ue000": 1, "\U00010000": 2, "a": 3, "\r": 4}
        dumped = receipt.jcs_dumps(s_obj)
        self.assertEqual(list(json.loads(dumped).keys()), ["\r", "a", "\U00010000", "\ue000"])

        for bad in (float("nan"), float("inf"), float("-inf"), (1 << 53), "\ud800"):
            with self.assertRaises(ValueError):
                receipt.jcs_dumps(bad)

    def test_domain_separated_ed25519_signatures_and_verifier_derived_assurance(self) -> None:
        seed1, pub1 = worker.generate_ed25519_keypair()
        seed2, pub2 = worker.generate_ed25519_keypair()
        def_sha = "sha256:" + ("a" * 64)
        rec = receipt.build_run_receipt(
            attempt_id="attempt-001",
            run_record_id="run-demo",
            mode="run",
            verdict="executed",
            definition_sha256=def_sha,
            argv=["python3", "run.py"],
            started_at="2026-12-24T00:00:00Z",
            finished_at="2026-12-24T00:00:02Z",
            exit_code=0,
            env_kind="oci-container",
            oci_image_ref="ghcr.io/opsci/pydata:1.0",
            oci_manifest_digest="sha256:" + ("b" * 64),
            inputs=[{"node": "ds-1", "sha256": "sha256:" + ("c" * 64)}],
            outputs=[{"node": "deriv-1", "path": "out/m.json", "raw_sha256": "sha256:" + ("d" * 64), "bytes": 16}],
            wall_ms=2000,
        )
        v0 = receipt.verify_receipt(rec)
        self.assertTrue(v0["valid"], v0["errors"])
        self.assertEqual(v0["assurance"], "reported")

        # Self-asserted `assurance` inside receipt must be rejected
        with_self_assurance = {**rec, "assurance": "quorum-2of2"}
        self.assertFalse(receipt.verify_receipt(with_self_assurance)["valid"])

        s1 = receipt.sign_receipt_ed25519(seed1, rec)
        v1 = receipt.verify_receipt(s1, expected_pubkey_hex=pub1, require_signature=True)
        self.assertTrue(v1["valid"], v1["errors"])
        self.assertEqual(v1["assurance"], "worker-signed")
        self.assertEqual(v1["receipt_sha256"], v0["receipt_sha256"])

        s2 = receipt.sign_receipt_ed25519(seed2, s1)
        v2 = receipt.verify_receipt(s2, require_signature=True)
        self.assertTrue(v2["valid"], v2["errors"])
        self.assertEqual(v2["assurance"], "quorum-2of2")

        # Tampering with exit_code invalidates signatures
        tampered = json.loads(json.dumps(s1))
        tampered["execution"]["exit_code"] = 1
        self.assertFalse(receipt.verify_receipt(tampered, require_signature=True)["valid"])

    def test_capture_command_run_detached_receipt_failed_attempt_persistence_and_datalad_duct(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            rokb = root / "rokb"
            gsync.init_rokb(rokb, dataset_name="t-receipts")
            (rokb / "experiments").mkdir(exist_ok=True)
            (rokb / "experiments" / "experiment-1.md").write_text(
                "---\n"
                "id: experiment-1\n"
                "type: experiment\n"
                "name: Exp 1\n"
                "created: '2026-12-24T00:00:00Z'\n"
                "modified: '2026-12-24T00:00:00Z'\n"
                "status: planned\n"
                "edges: []\n"
                "---\n\n# Exp 1\n",
                encoding="utf-8",
            )
            (rokb / "personas").mkdir(exist_ok=True)
            (rokb / "personas" / "persona-pi.md").write_text(
                "---\n"
                "id: persona-pi\n"
                "type: persona\n"
                "name: PI\n"
                "created: '2026-12-24T00:00:00Z'\n"
                "modified: '2026-12-24T00:00:00Z'\n"
                "persona-kind: researcher\n"
                "---\n\nPI.\n",
                encoding="utf-8",
            )
            gsync.sync_rokb(rokb)

            # 1. Failing command persists failed run-record + failed derivative + detached JCS receipt before raising!
            fail_py = root / "crash.py"
            fail_py.write_text("import sys\nsys.stderr.write('boom\\n')\nsys.exit(3)\n", encoding="utf-8")
            with self.assertRaises(RuntimeError):
                runner.capture_command_run(
                    rokb,
                    experiment_id="experiment-1",
                    command_argv=[sys.executable, "crash.py"],
                    output_specs=["analysis/crashed.json"],
                    run_id="run-crash",
                    explicit_run_root=str(root),
                    backend="native",
                )
            schema = gval.load_schema()
            errs_fail, _ = gval.validate(rokb, schema)
            self.assertEqual(errs_fail, [], f"Failed run-record must pass schema + receipt validation: {errs_fail}")

            rr_fail_fm, _ = gval.read_sidecar(rokb / "run-records" / "run-crash.md")
            self.assertEqual(rr_fail_fm["status"], "failed")
            self.assertEqual(rr_fail_fm["attempts"][0]["exit-code"], 3)
            r_rel_fail = rr_fail_fm["attempts"][0]["receipt-path"]
            self.assertTrue((rokb / r_rel_fail).is_file())

            # Publication citing the failed derivative must fail `glimmer lint` (`EXECUTION_FAILED_UNBLOCKED`)
            deriv_fail_id = rr_fail_fm["outputs"][0]["node"]
            (rokb / "pub-bad.md").write_text(
                "---\n"
                "id: pub-bad\n"
                "type: publication\n"
                "name: Bad Draft\n"
                "created: '2026-12-24T00:00:00Z'\n"
                "modified: '2026-12-24T00:00:00Z'\n"
                "pub-status: draft\n"
                f"upstream-pins:\n  - id: {deriv_fail_id}\n"
                "---\n\nText.\n",
                encoding="utf-8",
            )
            gsync.sync_rokb(rokb)
            lint.stamp_verification(rokb, "pub-bad", "persona-pi")
            nodes_l, _ = lint._load_graph(rokb)
            lint_codes = {i.code for i in lint.lint_publication("pub-bad", nodes_l, lint.compute_effective_hashes(nodes_l))}
            self.assertIn("EXECUTION_FAILED_UNBLOCKED", lint_codes)
            (rokb / "pub-bad.md").unlink()
            gsync.sync_rokb(rokb)

            # 2. Successful DataLad + `--duct` run emits detached JCS receipt with integer `wall_ms` & `peak_rss_bytes`
            ok_py = root / "ok.py"
            ok_py.write_text(
                "import json, pathlib\n"
                "pathlib.Path('analysis').mkdir(exist_ok=True)\n"
                "pathlib.Path('analysis/ok.json').write_text(json.dumps({'acc': 0.95}))\n",
                encoding="utf-8",
            )
            (root / ".datalad").mkdir(exist_ok=True)
            real_sub_run = subprocess.run

            def _fake_dl_duct_run(argv, *args, **kwargs):
                if argv and argv[0] == "duct":
                    p_idx = argv.index("-p")
                    prefix = argv[p_idx + 1]
                    Path(prefix + "info.json").write_text(
                        json.dumps({
                            "duct_version": "0.8.0",
                            "schema_version": "0.2",
                            "execution_summary": {"wall_clock_time": 1.234, "peak_rss": 65536000},
                        }),
                        encoding="utf-8",
                    )
                    inner = argv[p_idx + 2 :]
                    sep = inner.index("--")
                    return real_sub_run(inner[sep + 1 :], *args, **kwargs)
                return real_sub_run(argv, *args, **kwargs)

            with (
                patch("glimmer.tools.run.shutil.which", side_effect=lambda n: f"/usr/bin/{n}" if n in ("datalad", "duct") else None),
                patch("glimmer.tools.run.subprocess.run", side_effect=_fake_dl_duct_run),
                patch("glimmer.tools.run._git_head_sha", side_effect=["1" * 40, "2" * 40, "2" * 40]),
                patch("glimmer.tools.run._git_parent_sha", return_value="1" * 40),
                patch("glimmer.tools.run._is_git_regular_blob", return_value=False),
            ):
                manifest_out = root / "manifest.json"
                res_ok = runner.capture_command_run(
                    rokb,
                    experiment_id="experiment-1",
                    command_argv=[sys.executable, "ok.py"],
                    output_specs=["analysis/ok.json"],
                    run_id="run-ok",
                    explicit_run_root=str(root),
                    backend="datalad",
                    duct=True,
                    manifest_path=str(manifest_out),
                )
            self.assertTrue(res_ok["receipt-sha256"].startswith("sha256:"))
            rec_file = rokb / res_ok["receipt-path"]
            self.assertTrue(rec_file.is_file())
            rec_doc = json.loads(rec_file.read_text(encoding="utf-8"))
            self.assertEqual(rec_doc["schema"], "glimmer-run-receipt/1")
            self.assertEqual(rec_doc["resources"]["collector"], "con-duct")
            self.assertEqual(rec_doc["resources"]["wall_ms"], 1234)
            self.assertEqual(rec_doc["resources"]["peak_rss_bytes"], 65536000)

            errs_ok, _ = gval.validate(rokb, schema)
            self.assertEqual(errs_ok, [], errs_ok)

            # Tampering with detached `_receipts/<64-hex>.json` is caught by `glimmer validate`!
            orig_bytes = rec_file.read_bytes()
            tampered_doc = dict(rec_doc)
            tampered_doc["verdict"] = "mismatch"
            rec_file.write_bytes(receipt.jcs_bytes(tampered_doc) + b"\n")
            errs_tampered, _ = gval.validate(rokb, schema)
            self.assertTrue(any("receipt-sha256" in e for e in errs_tampered), errs_tampered)
            rec_file.write_bytes(orig_bytes)

    def test_worker_nofollow_symlink_rejection_decoded_pii_and_jcs_receipt(self) -> None:
        # 1. Decoded-string PII scanner catches `\nsub-J23000` and `sub-01`
        self.assertIn("sub-J23000", worker.scan_outputs_for_pii({"stdout": "hdr\nsub-J23000\n"}))
        self.assertIn("sub-01", worker.scan_outputs_for_pii({"stdout": "participant sub-01"}))
        self.assertEqual(worker.scan_outputs_for_pii({"note": "sub-cortical sub-network"}), [])

        # 2. Worker symlink inside `outputs/` is skipped via `lstat` + `O_NOFOLLOW`, and JCS receipt verifies!
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            secret_file = td / "host_secret.txt"
            secret_file.write_text("TOP_SECRET_TOKEN", encoding="utf-8")
            ident = worker.load_or_create_identity(td / "id.json", provider_id="node-jcs-1")

            script = (
                "import json, os, pathlib\n"
                "out = pathlib.Path('outputs')\n"
                "out.mkdir(exist_ok=True)\n"
                "(out / 'metrics.json').write_text(json.dumps({'r2': 0.77, 'n': 50}))\n"
                f"os.symlink({str(secret_file)!r}, out / 'stolen.txt')\n"
            )
            no_data_hash = hashlib.sha256(b"open-neural-commons:none").hexdigest()
            job = {
                "operation_id": "sha256:" + ("7" * 64),
                "project": "open-neural-commons",
                "approved_script": script,
                "operation": {
                    "project": "open-neural-commons",
                    "custody_tier": "open-public",
                    "code_sha256": hashlib.sha256(script.encode("utf-8")).hexdigest(),
                    "input_dataset_id": "none",
                    "input_dataset_hash": no_data_hash,
                    "nonce": "n-42",
                },
            }
            comp = worker.execute_job_isolated(job, ident, allow_test_sandbox_subprocess=True)
            self.assertNotIn("stolen.txt", comp["output_hashes"])
            self.assertIn("metrics.json", comp["output_hashes"])
            v_rec = receipt.verify_receipt(
                comp["run_receipt"],
                expected_pubkey_hex=ident["ed25519_pubkey_hex"],
                require_signature=True,
            )
            self.assertTrue(v_rec["valid"], v_rec["errors"])
            self.assertEqual(v_rec["assurance"], "worker-signed")
            self.assertEqual(comp["run_receipt"]["external"]["aex"]["assignment_nonce"], "n-42")


if __name__ == "__main__":
    unittest.main()
