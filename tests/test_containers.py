"""Container lookup, con/duct summaries and archive links. No DataLad or duct needed."""

import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from glimmer.tools import run as runner
from glimmer.tools.containers import registered_image
from glimmer.tools.doctor import _run_coverage
from glimmer.tools.importers import _dandi_links, _license_fields, _openneuro_links
from glimmer.tools.run import _duct_summary, capture_command_run, run_node
from glimmer.tools.sync import init_rokb


class ContainerLookup(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.sub = self.root / "code" / "containers"
        (self.sub / ".datalad").mkdir(parents=True)
        (self.sub / "images").mkdir()

    def config(self, text):
        (self.sub / ".datalad" / "config").write_text(text)

    def test_finds_image_in_subdataset_even_when_content_is_absent(self):
        self.config('[datalad "containers.bids-mriqc"]\n\timage = images/bids-mriqc--26.1.1.sif\n')
        (self.sub / "images" / "bids-mriqc--26.1.1.sif").symlink_to("../.git/annex/objects/missing")
        found = registered_image(self.root, "code/containers/bids-mriqc")
        self.assertEqual(found.name, "bids-mriqc--26.1.1.sif")
        self.assertFalse(found.is_file())

    def test_rejects_links_that_leave_the_dataset(self):
        self.config('[datalad "containers.x"]\n\timage = images/x.sif\n')
        (self.root / "secret.txt").write_text("s")
        (self.sub / "images" / "x.sif").symlink_to(self.root / "secret.txt")
        for name in ("code/containers/x", "/code/containers/x"):
            with self.subTest(name), self.assertRaises(LookupError):
                registered_image(self.root, name)

    def test_rejects_unknown_ambiguous_and_escaping_entries(self):
        self.config('[datalad "containers.two"]\n\timage = images/a.sif\n\timage = images/b.sif\n'
                    '[datalad "containers.out"]\n\timage = ../../../x.sif\n')
        for name in ("code/containers/none", "code/containers/two", "code/containers/out", "../x", "bare"):
            with self.subTest(name), self.assertRaises(LookupError):
                registered_image(self.root, name)


class DuctSummary(unittest.TestCase):
    def test_keeps_measurements_and_drops_host_and_user(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "info.json"
            path.write_text(json.dumps({
                "command": "secret-cmd", "duct_version": "1.0", "schema_version": "0.2",
                "system": {"hostname": "lab-host"}, "env": {"USER": "someone"}, "working_directory": "/home/someone",
                "execution_summary": {"wall_clock_time": 1.5, "peak_rss": 0, "working_directory": "/home/someone"},
            }))
            summary = _duct_summary(path)
        self.assertEqual(summary, {"collector": "con/duct", "collector-version": "1.0", "log-schema": "0.2",
                                   "wall-clock-time": 1.5, "peak-rss": 0})


class ArchiveLinks(unittest.TestCase):
    def test_openneuro_links_are_unspecified_and_exclude_the_dataset_itself(self):
        links = _openneuro_links({
            "ReferencesAndLinks": ["Paper (https://doi.org/10.1523/JNEUROSCI.1812-21.2022).",
                                   "https://doi.org/10.1016/S0140-6736(20)30183-5",
                                   "code: https://github.com/lab/repo.git", "doi:10.18112/openneuro.ds000001.v1.0.0"],
            "HowToAcknowledge": "Cite 10.1523/jneurosci.1812-21.2022",
        }, "doi:10.18112/openneuro.ds000001.v1.0.0")
        self.assertEqual([p["doi"] for p in links["related_publications"]],
                         ["10.1523/jneurosci.1812-21.2022", "10.1016/s0140-6736(20)30183-5"])
        self.assertEqual(links["related_code"], [{"url": "https://github.com/lab/repo", "relation": "unspecified"}])

    def test_dandi_links_keep_the_declared_relation(self):
        links = _dandi_links([
            {"url": "https://github.com/lab/map", "relation": "dcite:IsSupplementTo", "identifier": "map"},
            {"url": "https://doi.org/10.1038/s41593-025-02190-z", "relation": "dcite:IsDescribedBy"},
            {"url": "https://www.biorxiv.org/content/10.1101/2024.11.06.622308v2", "relation": "dcite:Cites",
             "identifier": "https://doi.org/10.1101/2024.11.06.622308"},
        ], "10.48324/dandi.001260")
        self.assertEqual(links["related_publications"], [
            {"doi": "10.1038/s41593-025-02190-z", "relation": "IsDescribedBy"},
            {"doi": "10.1101/2024.11.06.622308", "relation": "Cites"}])
        self.assertEqual(links["related_code"], [{"url": "https://github.com/lab/map", "relation": "IsSupplementTo"}])

    def test_page_suffixes_are_not_part_of_a_doi(self):
        for url in ("10.3389/fninf.2020.00001/full", "10.3389/fninf.2020.00001?download=true", "10.3389/fninf.2020.00001.pdf"):
            self.assertEqual(_dandi_links([{"url": "https://x.org/" + url}], "")["related_publications"][0]["doi"], "10.3389/fninf.2020.00001")

    def test_missing_fields_give_empty_lists(self):
        empty = {"related_publications": [], "related_code": []}
        self.assertEqual(_openneuro_links({}, ""), empty)
        self.assertEqual(_dandi_links(None, ""), empty)


class Licenses(unittest.TestCase):
    def test_known_licenses_become_spdx(self):
        for stated, spdx in (("CC0", "CC0-1.0"), ("CC BY 4.0", "CC-BY-4.0"), ("spdx:CC-BY-NC-4.0", "CC-BY-NC-4.0"), ("PDDL", "PDDL-1.0"), ("mit", "MIT")):
            with self.subTest(stated):
                self.assertEqual(_license_fields([stated]), {
                    "license": spdx, "license_status": "recognized", "license_url": f"https://spdx.org/licenses/{spdx}.html"})

    def test_unfamiliar_or_missing_text_is_never_guessed(self):
        for stated in ("CC BY", "CC0 except the stimuli", "ask the authors"):
            self.assertEqual(_license_fields([stated]), {"license": stated, "license_status": "unrecognized"})
        for stated in ([], [None], [""], ["  "]):
            self.assertEqual(_license_fields(stated), {"license": None, "license_status": "missing"})


class RunCoverage(unittest.TestCase):
    def test_lists_only_results_without_an_executed_run(self):
        run = lambda status, node: (Path(), {"type": "run-record", "status": status, "outputs": [{"node": node}]}, "")
        nodes = {d: (Path(), {"type": "derivative"}, "") for d in ("a", "b", "c")}
        report = _run_coverage({**nodes, "r1": run("executed", "a"), "r2": run("planned", "b")})
        self.assertEqual(report, {"derivatives": 3, "without-run-record": ["b", "c"]})


# Writes two equal outputs the way git-annex stores them: links to one content-named object.
ANNEX_SCRIPT = """
import hashlib, os, pathlib
data = pathlib.Path("value.txt").read_bytes()
digest = hashlib.md5(data).hexdigest()
obj = pathlib.Path(".git/annex/objects") / f"MD5E-s{len(data)}--{digest}.bin"
obj.parent.mkdir(parents=True, exist_ok=True)
obj.unlink(missing_ok=True)
obj.write_bytes(data)
os.makedirs("out", exist_ok=True)
for name in ("a.bin", "b.bin"):
    path = pathlib.Path("out", name)
    path.unlink(missing_ok=True)
    path.symlink_to(os.path.relpath(obj, "out"))
"""


class AnnexedOutputs(unittest.TestCase):
    def test_outputs_keep_their_paths_and_rerun_detects_drift(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        rokb = root / "rokb"
        init_rokb(rokb, dataset_name="t")
        (rokb / "experiments").mkdir(exist_ok=True)
        (rokb / "experiments" / "experiment-x.md").write_text(
            "---\nid: experiment-x\ntype: experiment\nname: x\ncreated: '2026-01-01'\nstatus: planned\nedges: []\n---\n\n# x\n")
        (root / "value.txt").write_text("first")
        (root / "make.py").write_text(ANNEX_SCRIPT)
        result = capture_command_run(
            rokb, experiment_id="experiment-x", command_argv=[sys.executable, "make.py"], run_id="run-x",
            input_specs=["make.py"], output_specs=["out/a.bin"], explicit_run_root=str(root), backend="native")
        self.assertEqual(sorted(o["output-path"] for o in result["outputs"]), ["out/a.bin", "out/b.bin"])

        def rerun():
            return run_node(rokb, "run-x", mode="reproduce", offline=True, no_container=True, run_root=root)

        # A plain file with the same bytes must not replace the git-annex link.
        link = os.readlink(root / "out" / "a.bin")
        def write_plain(*_args, **_kwargs):
            for name in ("a.bin", "b.bin"):
                (root / "out" / name).write_text("first")
            return 0, "host", ""
        with patch.object(runner, "execute", side_effect=write_plain):
            self.assertEqual(rerun().verdict, "verified")
        self.assertEqual(os.readlink(root / "out" / "a.bin"), link)

        same = rerun()
        self.assertEqual(same.verdict, "verified", same.notes)
        (root / "value.txt").write_text("other")
        self.assertEqual(rerun().verdict, "mismatch")

        # A command that writes nothing must not pass on the strength of the earlier files.
        (root / "value.txt").write_text("first")
        rerun()
        before = os.readlink(root / "out" / "a.bin")
        with patch.object(runner, "execute", return_value=(0, "did nothing", "")):
            idle = rerun()
        self.assertEqual(idle.verdict, "error")
        self.assertIn("missing", idle.notes)
        self.assertEqual(os.readlink(root / "out" / "a.bin"), before)


if __name__ == "__main__":
    unittest.main()
