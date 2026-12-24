"""Phase 4 Tests for Unified `glimmer worker` (Tier-0 OCI + DataLad Staging & Tier-1 IRB Enclave)."""

from __future__ import annotations

import hashlib
import hmac
import json
from pathlib import Path
import secrets
import tempfile
import unittest

from glimmer.tools import receipt, worker


class TestUnifiedWorkerEnclaveAndDataLad(unittest.TestCase):
    def test_worker_selftest_enclave_replay_hmac_ast_and_jcs_receipt(self) -> None:
        rep = worker.run_worker_selftest()
        self.assertTrue(rep["ok"], json.dumps(rep, indent=2))
        for gate_name, passed in rep["gates"].items():
            self.assertTrue(passed, f"Gate failed: {gate_name}")

    def test_hash_directory_ignores_symlinks_and_verifies_mounted_datasets(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            ds = td / "ads_slice"
            ds.mkdir()
            (ds / "a.json").write_text('{"x":1}\n', encoding="utf-8")
            outside = td / "secret.txt"
            outside.write_text("sub-99999", encoding="utf-8")
            h_before = worker.hash_directory(ds)
            (ds / "z_link.txt").symlink_to(outside)
            h_after = worker.hash_directory(ds)
            self.assertEqual(h_before, h_after, "Symlinks inside dataset dir must be ignored via O_NOFOLLOW")

            ok_hash = worker.verify_job_input(
                {
                    "operation": {
                        "project": "ads",
                        "input_dataset_id": "ads-slice",
                        "input_dataset_hash": h_before,
                    }
                },
                mounted_dataset_dirs={"ads-slice": ds},
            )
            self.assertEqual(ok_hash, h_before)

            with self.assertRaisesRegex(ValueError, "Refusing"):
                worker.verify_job_input(
                    {
                        "operation": {
                            "project": "ads",
                            "input_dataset_id": "ads-slice",
                            "input_dataset_hash": "0" * 64,
                        }
                    },
                    mounted_dataset_dirs={"ads-slice": ds},
                )

    def test_stage_datalad_inputs_and_code_commit_binding_in_signed_jcs_receipt(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            dl_dir = td / "dl_study"
            (dl_dir / "derivatives").mkdir(parents=True)
            f1 = dl_dir / "derivatives" / "table.json"
            f1.write_text(json.dumps({"rows": 42}), encoding="utf-8")
            f1_sha = hashlib.sha256(f1.read_bytes()).hexdigest()

            # Path traversal in datalad_inputs must fail closed
            with self.assertRaisesRegex(ValueError, "Refusing"):
                worker.stage_datalad_inputs(dl_dir, ["../outside.txt"])

            script = (
                "import json, os, pathlib\n"
                "ds = pathlib.Path(os.environ['GLIMMER_DATASET_DIR'])\n"
                "out = pathlib.Path(os.environ['GLIMMER_OUT_DIR'])\n"
                "d = json.loads((ds / 'derivatives' / 'table.json').read_text())\n"
                "(out / 'metrics.json').write_text(json.dumps({'rows': d['rows']}))\n"
            )
            code_sha = hashlib.sha256(script.encode("utf-8")).hexdigest()
            ident = worker.load_or_create_identity(
                td / "id.json",
                provider_id="datalad-swarm-node",
                custody_tier="open-public",
                pinned_image="glimmer-pydata",
                datalad_dataset_dir=str(dl_dir),
            )
            self.assertEqual(ident["pinned_image"], worker.CURATED_BASE_IMAGES["glimmer-pydata"])

            # Container command bind-mounts /dataset:ro when dataset_dir is resolved
            c_cmd = worker.build_isolated_container_command(
                "podman",
                work_dir=td,
                pinned_image="glimmer-neuro",
                dataset_dir=dl_dir,
                params={"alpha": 0.05},
            )
            self.assertIn("--network=none", c_cmd)
            self.assertIn("GLIMMER_DATASET_DIR=/dataset", c_cmd)
            self.assertTrue(any(arg.endswith(":/dataset:ro") for arg in c_cmd))

            comp = worker.execute_job_isolated(
                {
                    "operation_id": "sha256:" + ("c" * 64),
                    "project": "open-neural-commons",
                    "approved_script": script,
                    "operation": {
                        "project": "open-neural-commons",
                        "custody_tier": "open-public",
                        "recipe_id": "dl-table-count",
                        "code_sha256": code_sha,
                        "code_repo": "https://glimmer.science/git/open-neural-commons/code.git",
                        "code_commit": "e" * 40,
                        "code_entrypoint": "analysis/dl-table-count.py",
                        "input_dataset_id": "dataset-dl-study",
                        "input_dataset_hash": f1_sha,
                        "datalad_inputs": ["derivatives/table.json"],
                    },
                },
                ident,
                allow_test_sandbox_subprocess=True,
            )
            self.assertEqual(comp["exit_code"], 0)
            self.assertEqual(comp["metrics"]["rows"], 42)
            rec = comp["run_receipt"]
            self.assertEqual(rec["code"]["repo"], "https://glimmer.science/git/open-neural-commons/code.git")
            self.assertEqual(rec["code"]["commit"], "e" * 40)
            self.assertEqual(rec["code"]["entrypoint"], "analysis/dl-table-count.py")
            v = receipt.verify_receipt(rec, expected_pubkey_hex=ident["ed25519_pubkey_hex"], require_signature=True)
            self.assertTrue(v["valid"], v["errors"])
            self.assertEqual(v["assurance"], "worker-signed")

    def test_enclave_owner_approved_pin_recipe_persistence(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            ds = td / "ds"
            ds.mkdir()
            (ds / "m.json").write_text('{"v":7}', encoding="utf-8")
            ds_hash = worker.hash_directory(ds)
            recipes = td / "recipes"
            wtok = secrets.token_hex(12)
            script = (
                "import json, os, pathlib\n"
                "ds = pathlib.Path(os.environ['GLIMMER_DATASET_DIR'])\n"
                "out = pathlib.Path(os.environ['GLIMMER_OUT_DIR'])\n"
                "v = json.loads((ds / 'm.json').read_text())['v']\n"
                "(out / 'metrics.json').write_text(json.dumps({'v': v}))\n"
            )
            c_sha = hashlib.sha256(script.encode("utf-8")).hexdigest()
            op_id = "sha256:" + ("d" * 64)
            app_sig = hmac.new(wtok.encode("utf-8"), f"approved|{op_id}|{c_sha}|pin_recipe".encode("utf-8"), hashlib.sha256).hexdigest()

            ident = worker.load_or_create_identity(
                td / "enclave.json",
                provider_id="mac-studio-nj",
                custody_tier="restricted-irb",
                execution_backend="enclave-sandbox",
                worker_token=wtok,
                mounted_dataset_dirs={"ads-ds": str(ds)},
                recipes_dir=str(recipes),
                allow_owner_approved_scripts=True,
            )
            comp = worker.execute_job_isolated(
                {
                    "operation_id": op_id,
                    "project": "ads",
                    "kind": "custom",
                    "approved_script": script,
                    "approved_by": "shady@opsci.io",
                    "approval_mode": "pin_recipe",
                    "pin_recipe_id": "ads-pinned-v7",
                    "approval_sig": app_sig,
                    "operation": {
                        "project": "ads",
                        "custody_tier": "restricted-irb",
                        "recipe_id": "ads-pinned-v7",
                        "code_sha256": c_sha,
                        "input_dataset_id": "ads-ds",
                        "input_dataset_hash": ds_hash,
                    },
                },
                ident,
                allow_test_sandbox_subprocess=True,
            )
            self.assertEqual(comp["exit_code"], 0)
            self.assertEqual(comp["metrics"]["v"], 7)
            self.assertTrue((recipes / "ads-pinned-v7.py").is_file())


if __name__ == "__main__":
    unittest.main()
