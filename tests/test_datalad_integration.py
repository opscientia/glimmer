"""Tests for deep DataLad + git-annex integration in glimmer-rokb."""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from glimmer.tools.doctor import check_environment, main as doctor_main, run_doctor
from glimmer.tools.run import capture_command_run, parse_annex_key, sha256_file
from glimmer.tools.sync import init_rokb, sync_rokb


def _bootstrap_study(tmp_path: Path) -> tuple[Path, Path]:
    rokb = tmp_path / "research-program"
    init_rokb(rokb, dataset_name="DataLad Integration Study")
    exp_md = rokb / "experiments" / "experiment-demo.md"
    exp_md.parent.mkdir(parents=True, exist_ok=True)
    exp_md.write_text(
        "---\n"
        "id: experiment-demo\n"
        "type: experiment\n"
        "name: Demo Experiment\n"
        "created: '2026-12-11T00:00:00+00:00'\n"
        "modified: '2026-12-11T00:00:00+00:00'\n"
        "status: active\n"
        "edges:\n"
        "  - type: in-program\n"
        "    target: program-datalad-integration-study\n"
        "---\n\n"
        "# Demo Experiment\n",
        encoding="utf-8",
    )
    sync_rokb(rokb, check=False)
    return tmp_path, rokb


class TestDataLadIntegration(unittest.TestCase):
    def test_parse_annex_key_unmaterialized_sha256e_and_doctor_verification(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            proj, rokb = _bootstrap_study(Path(tmp))
            payload = b"synthetic-4gb-bold-proxy"
            digest = hashlib.sha256(payload).hexdigest()
            annex_key = f"SHA256E-s{len(payload)}--{digest}.nii.gz"

            data_dir = proj / "data"
            data_dir.mkdir(parents=True, exist_ok=True)
            fake_target = f"../.git/annex/objects/ab/cd/{annex_key}/{annex_key}"
            in_link = data_dir / "bold.nii.gz"
            os.symlink(fake_target, in_link)

            self.assertTrue(in_link.is_symlink())
            self.assertFalse(in_link.exists())

            parsed = parse_annex_key(in_link)
            self.assertIsNotNone(parsed)
            assert parsed is not None
            self.assertEqual(parsed["key"], annex_key)
            self.assertEqual(parsed["algorithm"], "SHA256")
            self.assertEqual(parsed["size"], len(payload))
            self.assertEqual(parsed["digest"], digest)
            self.assertEqual(sha256_file(in_link), f"sha256:{digest}")

            script = proj / "analyze.py"
            script.write_text(
                "import json, pathlib\n"
                "pathlib.Path('analysis').mkdir(exist_ok=True)\n"
                "pathlib.Path('analysis/summary.json').write_text(json.dumps({'ok': True}))\n",
                encoding="utf-8",
            )
            res = capture_command_run(
                rokb,
                experiment_id="experiment-demo",
                command_argv=[sys.executable, "analyze.py"],
                input_specs=["data/bold.nii.gz"],
                output_specs=["analysis/summary.json"],
                explicit_run_root=str(proj),
                backend="native",
            )
            self.assertEqual(res["provenance-engine"], "glimmer-native")
            self.assertEqual(res["inputs"][0]["datalad-annex-key"], annex_key)
            self.assertEqual(res["inputs"][0]["sha256"], f"sha256:{digest}")

            doc = run_doctor(rokb, project_root=proj)
            self.assertTrue(doc["passed"], doc["violations"])
            self.assertGreaterEqual(doc["sha256-verified"], 3)

            bad_digest = "0" * 64
            in_link.unlink()
            os.symlink(
                f"../.git/annex/objects/00/00/SHA256E-s10--{bad_digest}.nii.gz/SHA256E-s10--{bad_digest}.nii.gz",
                in_link,
            )
            doc_bad = run_doctor(rokb, project_root=proj)
            self.assertFalse(doc_bad["passed"])
            self.assertTrue(any("INPUT ANNEX SHA DRIFT" in v for v in doc_bad["violations"]))

    def test_doctor_env_standalone_and_require_datalad_gate(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            proj, rokb = _bootstrap_study(Path(tmp))
            with patch(
                "glimmer.tools.doctor.shutil.which",
                side_effect=lambda name: "/usr/bin/git" if name == "git" else None,
            ):
                env = check_environment(proj)
                self.assertEqual(env["tier"], "tier-1-glimmer-native")
                self.assertFalse(env["datalad-ready"])
                self.assertTrue(any("glimmer-rokb[datalad]" in r for r in env["remediation"]))

                buf_ok = io.StringIO()
                with contextlib.redirect_stdout(buf_ok):
                    rc_ok = doctor_main(["--env", "--project-root", str(proj), "--json"])
                self.assertEqual(rc_ok, 0)
                payload = json.loads(buf_ok.getvalue())
                self.assertTrue(payload["passed"])
                self.assertEqual(payload["tier"], "tier-1-glimmer-native")

                buf_fail = io.StringIO()
                with contextlib.redirect_stdout(buf_fail):
                    rc_fail = doctor_main(["--env", "--require-datalad", "--project-root", str(proj), "--json"])
                self.assertEqual(rc_fail, 1)
                payload_fail = json.loads(buf_fail.getvalue())
                self.assertFalse(payload_fail["passed"])

                (proj / "glimmer.yaml").write_text("require-datalad: true\n", encoding="utf-8")
                doc_res = run_doctor(rokb, project_root=proj)
                self.assertFalse(doc_res["passed"])
                self.assertTrue(any("DATALAD BACKEND UNAVAILABLE" in v for v in doc_res["violations"]))

    def test_capture_backend_datalad_fail_closed_and_mocked_datalad_run(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            proj, rokb = _bootstrap_study(Path(tmp))
            script = proj / "make_out.py"
            script.write_text(
                "import json, pathlib\n"
                "pathlib.Path('analysis').mkdir(exist_ok=True)\n"
                "pathlib.Path('analysis/res.json').write_text(json.dumps({'val': 42}))\n",
                encoding="utf-8",
            )

            with patch("glimmer.tools.run.shutil.which", return_value=None):
                with self.assertRaisesRegex(RuntimeError, r"glimmer-rokb\[datalad\]"):
                    capture_command_run(
                        rokb,
                        experiment_id="experiment-demo",
                        command_argv=[sys.executable, "make_out.py"],
                        output_specs=["analysis/res.json"],
                        explicit_run_root=str(proj),
                        backend="datalad",
                    )

            with patch(
                "glimmer.tools.run.shutil.which",
                side_effect=lambda name: "/usr/local/bin/datalad" if name == "datalad" else None,
            ):
                with self.assertRaisesRegex(RuntimeError, "not a DataLad dataset"):
                    capture_command_run(
                        rokb,
                        experiment_id="experiment-demo",
                        command_argv=[sys.executable, "make_out.py"],
                        output_specs=["analysis/res.json"],
                        explicit_run_root=str(proj),
                        backend="datalad",
                    )

                (proj / ".datalad").mkdir()
                captured_cmds: list[list[str]] = []
                fake_commit = "a" * 40
                real_run = subprocess.run

                def _fake_subprocess_run(argv, *args, **kwargs):
                    if argv and argv[0] == "/usr/local/bin/datalad":
                        captured_cmds.append(list(argv))
                        sep = argv.index("--")
                        return real_run(argv[sep + 1 :], *args, **kwargs)
                    return real_run(argv, *args, **kwargs)

                with (
                    patch("glimmer.tools.run.subprocess.run", side_effect=_fake_subprocess_run),
                    patch("glimmer.tools.run._git_head_sha", side_effect=["b" * 40, *[fake_commit] * 9]),
                    patch("glimmer.tools.run._git_parent_sha", return_value="b" * 40),
                    patch("glimmer.tools.run._is_git_regular_blob", return_value=False),
                ):
                    res = capture_command_run(
                        rokb,
                        experiment_id="experiment-demo",
                        command_argv=[sys.executable, "make_out.py"],
                        output_specs=["analysis/res.json"],
                        explicit_run_root=str(proj),
                        backend="auto",
                    )
                self.assertEqual(len(captured_cmds), 1)
                self.assertEqual(captured_cmds[0][:3], ["/usr/local/bin/datalad", "run", "-d"])
                self.assertIn("--explicit", captured_cmds[0])
                self.assertEqual(res["provenance-engine"], "datalad-run")
                self.assertEqual(res["datalad-run-commit"], fake_commit)


if __name__ == "__main__":
    unittest.main()
