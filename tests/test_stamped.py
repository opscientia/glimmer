"""`glimmer stamped` must not credit evidence that is not there."""

from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from glimmer.tools.run import capture_command_run
from glimmer.tools.stamped import PRINCIPLES, check_stamped
from glimmer.tools.sync import init_rokb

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
        self.assertEqual({s for c, s in status.items() if c not in HUMAN}, {"missing"})

    def test_native_run_earns_hashes_but_not_an_environment(self):
        (self.rokb / "experiments").mkdir(exist_ok=True)
        (self.rokb / "experiments" / "experiment-x.md").write_text(
            "---\nid: experiment-x\ntype: experiment\nname: x\ncreated: '2026-01-01'\nstatus: planned\nedges: []\n---\n\n# x\n")
        (self.root / "make.py").write_text("import os; os.makedirs('out', exist_ok=True); open('out/a.txt', 'w').write('1')")
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)
        capture_command_run(self.rokb, experiment_id="experiment-x", command_argv=[sys.executable, "make.py"],
                            explicit_run_root=str(self.root), backend="native")
        status = self.status()
        for code in ("S.1", "T.1", "T.4", "A.1", "A.2"):
            self.assertEqual(status[code], "found", code)
        for code in ("T.5", "P.1", "P.2", "P.3", "S.2", "D.1"):
            self.assertEqual(status[code], "missing", code)
        self.assertEqual(status["T.3"], "partial")


if __name__ == "__main__":
    unittest.main()
