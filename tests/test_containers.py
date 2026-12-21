"""Container lookup, con/duct summaries and archive links. No DataLad or duct needed."""

import json
from pathlib import Path
import tempfile
import unittest

from glimmer.tools.containers import registered_image
from glimmer.tools.importers import _dandi_links, _openneuro_links
from glimmer.tools.run import _duct_summary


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

    def test_missing_fields_give_empty_lists(self):
        empty = {"related_publications": [], "related_code": []}
        self.assertEqual(_openneuro_links({}, ""), empty)
        self.assertEqual(_dandi_links(None, ""), empty)


if __name__ == "__main__":
    unittest.main()
