"""`glimmer stamped` must not credit evidence that is not there."""

import contextlib
import io
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from glimmer.tools.run import capture_command_run
from glimmer.tools.query import main as query_main
from glimmer.tools.stamped import PRINCIPLES, check_stamped, main
from glimmer.tools.sync import init_rokb
from glimmer.tools.validate import load_schema, read_sidecar, validate

HUMAN = {"M.1", "M.2", "M.3", "M.4", "E.1", "D.2"}


class Stamped(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.rokb = self.root / "rokb"
        init_rokb(self.rokb, dataset_name="t")

    def status(self):
        return {i["code"]: i["status"] for i in check_stamped(self.rokb, self.root)["items"]}

    def test_empty_project_gets_no_credit(self):
        status = self.status()
        self.assertEqual(len(PRINCIPLES), 20)
        self.assertEqual({c for c, s in status.items() if s == "review"}, HUMAN)
        self.assertEqual({s for c, s in status.items() if c not in HUMAN}, {"missing", "none"})

    def test_native_run_earns_hashes_but_not_an_environment(self):
        (self.rokb / "experiments").mkdir(exist_ok=True)
        (self.rokb / "experiments" / "experiment-x.md").write_text(
            "---\nid: experiment-x\ntype: experiment\nname: x\ncreated: '2026-01-01'\nstatus: planned\nedges: []\n---\n\n# x\n")
        (self.root / "make.py").write_text("import os; os.makedirs('out', exist_ok=True); open('out/a.txt', 'w').write('1')")
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)
        capture_command_run(self.rokb, experiment_id="experiment-x", command_argv=[sys.executable, "make.py"],
                            explicit_run_root=str(self.root), backend="native")
        status = self.status()
        for code in ("T.4", "A.2"):
            self.assertEqual(status[code], "found", code)
        for code in ("S.1", "T.1", "A.1"):
            self.assertEqual(status[code], "partial", code)
        for code in ("T.5", "P.1", "P.2", "P.3", "S.2", "D.1"):
            self.assertEqual(status[code], "missing", code)
        self.assertEqual((status["T.2"], status["T.3"]), ("missing", "missing"))  # nothing committed yet
        subprocess.run(["git", "-C", str(self.root), "add", "."], check=True)
        self.assertEqual(self.status()["T.3"], "partial")

    def test_fake_evidence_earns_nothing(self):
        (self.rokb / "run-records").mkdir(exist_ok=True)
        (self.rokb / "run-records" / "r.md").write_text(
            "---\nid: run-r\ntype: run-record\nname: r\nstatus: executed\ncontainer-image: fake\ncontainer-digest: TBD\n"
            "workflow-definition-sha: TBD\nworkflow-script: /elsewhere/x.py\ncommand: x\n"
            "inputs: [{node: d, path: ../a, sha256: nonsense}]\noutputs: []\n---\n")
        (self.root / ".datalad").mkdir()
        (self.root / ".datalad" / "config").write_text('[datalad "containers.fake"]\n\timage = nope.sif\n')
        (self.root / "LICENSE-notes.txt").write_text("\n")
        status = self.status()
        for code in ("S.1", "S.2", "T.1", "T.2", "T.5", "A.2", "P.1", "P.2", "P.3"):
            self.assertEqual(status[code], "missing", code)

    def test_a_run_joins_its_own_study_and_forgets_the_last_attempt(self):
        self.node("program", "program-a", "program-kind: study\n")
        self.node("program", "program-b", "program-kind: study\n")
        self.node("experiment", "experiment-x", "status: planned\n", "[{type: in-program, target: program-b}]")
        (self.root / "make.py").write_text("import os; os.makedirs('out', exist_ok=True); open('out/a.txt', 'w').write('1')")
        (self.root / "value.txt").write_text("2")
        run = lambda *cmd: capture_command_run(
            self.rokb, experiment_id="experiment-x", command_argv=list(cmd), run_id="run-x", input_specs=["value.txt"],
            output_specs=["out/a.txt"], explicit_run_root=str(self.root), backend="native")
        run(sys.executable, "make.py")
        record = lambda: read_sidecar(self.rokb / "run-records" / "run-x.md")[0]
        self.assertEqual([e["target"] for e in record()["edges"] if e["type"] == "in-program"], ["program-b"])
        self.assertIn("workflow-definition-sha", record())
        run("cp", "value.txt", "out/a.txt")
        self.assertNotIn("workflow-definition-sha", record())

    def test_license_can_be_recorded_by_hand(self):
        self.node("dataset", "dataset-a", "license: CC0-1.0\n")
        self.assertEqual(self.status()["D.3"], "found")
        self.node("dataset", "dataset-a", "metrics: [1]\n")
        self.assertEqual(self.status()["D.3"], "missing")

    def node(self, kind, name, extra="", edges="[]"):
        folder = self.rokb / f"{kind}s"
        folder.mkdir(exist_ok=True)
        path = folder / f"{name}.md"
        path.write_text(f"---\nid: {name}\ntype: {kind}\nname: {name}\ncreated: '2026-01-01'\n{extra}edges: {edges}\n---\n\n# {name}\n")
        return path

    def run_cli(self, *args):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            main([str(self.rokb), "--project-root", str(self.root), *args])
        return out.getvalue()

    def test_written_fields_can_be_queried_and_judgments_survive_a_refresh(self):
        path = self.rokb / "index.md"  # a new graph starts with one program node
        program = read_sidecar(path)[0]["id"]
        self.run_cli("--write", "--judge", "S.2=met", "--by", "persona-lead", "--note", "checked")
        self.run_cli("--write")
        saved = read_sidecar(path)[0]["stamped"]
        self.assertEqual(saved["S2"]["status"], "missing")
        self.assertEqual((saved["S2"]["judgment"], saved["S2"]["judged-by"]), ("met", "persona-lead"))
        self.assertNotIn("S2", saved["must-open"])
        self.assertIn("P2", saved["must-open"])
        self.assertEqual(sum(isinstance(v, dict) for v in saved.values()), 20)
        with contextlib.redirect_stdout(io.StringIO()) as out:
            query_main(["query", str(self.rokb), "--type", "program", "--field", "stamped.S2.status=missing", "--format", "ids"])
        self.assertIn(program, out.getvalue())
        path.write_text(path.read_text().replace("judged-by: persona-lead", "judged-by: ''"))
        self.assertTrue(any("judged-by" in e for e in validate(self.rokb, load_schema())[0]))

    def test_judgment_needs_a_name_and_a_known_code(self):
        for args in (["--write", "--judge", "S.2=met"], ["--write", "--by", "x", "--judge", "Z.9=met"], ["--by", "x", "--judge", "S.2=met"]):
            with self.subTest(args), contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                self.run_cli(*args)

    def test_studies_in_one_graph_are_checked_separately(self):
        self.node("program", "program-a", "program-kind: study\n")
        self.node("program", "program-b", "program-kind: study\n")
        self.node("dataset", "dataset-a", "data-remote: [x]\n", "[{type: in-program, target: program-a}]")
        status = lambda p: next(i["status"] for i in check_stamped(self.rokb, self.root, p)["items"] if i["code"] == "D.1")
        self.assertEqual((status("program-a"), status("program-b")), ("partial", "none"))


if __name__ == "__main__":
    unittest.main()
