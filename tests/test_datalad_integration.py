"""Tests for deep DataLad + git-annex integration in glimmer-rokb."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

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


def test_parse_annex_key_unmaterialized_sha256e_and_doctor_verification(tmp_path: Path):
    proj, rokb = _bootstrap_study(tmp_path)
    payload = b"synthetic-4gb-bold-proxy"
    digest = hashlib.sha256(payload).hexdigest()
    annex_key = f"SHA256E-s{len(payload)}--{digest}.nii.gz"

    # Simulate an unmaterialized (datalad-dropped) git-annex symlink
    data_dir = proj / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    fake_target = f"../.git/annex/objects/ab/cd/{annex_key}/{annex_key}"
    in_link = data_dir / "bold.nii.gz"
    os.symlink(fake_target, in_link)

    assert in_link.is_symlink()
    assert not in_link.exists()  # dropped / unmaterialized

    parsed = parse_annex_key(in_link)
    assert parsed is not None
    assert parsed["key"] == annex_key
    assert parsed["algorithm"] == "SHA256"
    assert parsed["size"] == len(payload)
    assert parsed["digest"] == digest
    assert sha256_file(in_link) == f"sha256:{digest}"

    # Capture a run using the unmaterialized annex symlink as input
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
    assert res["provenance-engine"] == "glimmer-native"
    assert res["inputs"][0]["datalad-annex-key"] == annex_key
    assert res["inputs"][0]["sha256"] == f"sha256:{digest}"

    # Doctor verifies the unmaterialized SHA256E annex key in <1 ms with 0 violations
    doc = run_doctor(rokb, project_root=proj)
    assert doc["passed"], doc["violations"]
    assert doc["sha256-verified"] >= 3  # script + unmaterialized annex input + output

    # Tamper the symlink to a different annex SHA256E -> doctor MUST catch drift!
    bad_digest = "0" * 64
    in_link.unlink()
    os.symlink(f"../.git/annex/objects/00/00/SHA256E-s10--{bad_digest}.nii.gz/SHA256E-s10--{bad_digest}.nii.gz", in_link)
    doc_bad = run_doctor(rokb, project_root=proj)
    assert not doc_bad["passed"]
    assert any("INPUT ANNEX SHA DRIFT" in v for v in doc_bad["violations"])


def test_doctor_env_standalone_and_require_datalad_gate(tmp_path: Path, monkeypatch, capsys):
    proj, rokb = _bootstrap_study(tmp_path)

    # Simulate an environment without datalad/git-annex
    monkeypatch.setattr("glimmer.tools.doctor.shutil.which", lambda name: "/usr/bin/git" if name == "git" else None)
    env = check_environment(proj)
    assert env["tier"] == "tier-1-glimmer-native"
    assert not env["datalad-ready"]
    assert any("glimmer-rokb[datalad]" in r for r in env["remediation"])

    # Standalone `glimmer doctor --env --json` exits 0 without --require-datalad
    rc_ok = doctor_main(["--env", "--project-root", str(proj), "--json"])
    assert rc_ok == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["passed"] is True
    assert payload["tier"] == "tier-1-glimmer-native"

    # `--require-datalad` fails closed
    rc_fail = doctor_main(["--env", "--require-datalad", "--project-root", str(proj), "--json"])
    assert rc_fail == 1
    payload_fail = json.loads(capsys.readouterr().out)
    assert payload_fail["passed"] is False

    # Project-level `glimmer.yaml` with `require-datalad: true` enforces the gate automatically
    (proj / "glimmer.yaml").write_text("require-datalad: true\n", encoding="utf-8")
    doc_res = run_doctor(rokb, project_root=proj)
    assert not doc_res["passed"]
    assert any("DATALAD BACKEND UNAVAILABLE" in v for v in doc_res["violations"])


def test_capture_backend_datalad_fail_closed_and_mocked_datalad_run(tmp_path: Path, monkeypatch):
    proj, rokb = _bootstrap_study(tmp_path)
    script = proj / "make_out.py"
    script.write_text(
        "import json, pathlib\n"
        "pathlib.Path('analysis').mkdir(exist_ok=True)\n"
        "pathlib.Path('analysis/res.json').write_text(json.dumps({'val': 42}))\n",
        encoding="utf-8",
    )

    # 1. Fail closed when --backend datalad is requested without datalad on PATH
    monkeypatch.setattr("glimmer.tools.run.shutil.which", lambda name: None)
    with pytest.raises(RuntimeError, match="glimmer-rokb\\[datalad\\]"):
        capture_command_run(
            rokb,
            experiment_id="experiment-demo",
            command_argv=[sys.executable, "make_out.py"],
            output_specs=["analysis/res.json"],
            explicit_run_root=str(proj),
            backend="datalad",
        )

    # 2. Fail closed when datalad exists, but project has no `.datalad/`
    monkeypatch.setattr("glimmer.tools.run.shutil.which", lambda name: "/usr/local/bin/datalad" if name == "datalad" else None)
    with pytest.raises(RuntimeError, match="not a DataLad dataset"):
        capture_command_run(
            rokb,
            experiment_id="experiment-demo",
            command_argv=[sys.executable, "make_out.py"],
            output_specs=["analysis/res.json"],
            explicit_run_root=str(proj),
            backend="datalad",
        )

    # 3. Auto-detect `.datalad/` and route through `datalad run`, capturing commit SHA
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

    monkeypatch.setattr("glimmer.tools.run.subprocess.run", _fake_subprocess_run)
    monkeypatch.setattr("glimmer.tools.run._git_head_sha", lambda _dir: fake_commit)
    monkeypatch.setattr("glimmer.tools.run._is_git_regular_blob", lambda *_a: False)

    res = capture_command_run(
        rokb,
        experiment_id="experiment-demo",
        command_argv=[sys.executable, "make_out.py"],
        output_specs=["analysis/res.json"],
        explicit_run_root=str(proj),
        backend="auto",
    )
    assert len(captured_cmds) == 1
    assert captured_cmds[0][:3] == ["/usr/local/bin/datalad", "run", "-d"]
    assert "--explicit" in captured_cmds[0]
    assert res["provenance-engine"] == "datalad-run"
    assert res["datalad-run-commit"] == fake_commit
