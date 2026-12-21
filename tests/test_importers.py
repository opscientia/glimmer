"""Unit tests for canonical OpenNeuro (BIDS/DataLad) & DANDI (NWB/DataLad) importers."""

from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

from glimmer.tools.doctor import run_doctor
from glimmer.tools.importers import (
    fetch_batch,
    fetch_dandi_dandiset,
    fetch_openneuro_dataset,
    import_records_into_rokb,
)
from glimmer.tools.sync import init_rokb


def _mock_http(url: str, *, payload=None, timeout=20.0):
    if "openneuro.org" in url:
        ds_id = payload["variables"]["id"]
        return {
            "data": {
                "dataset": {
                    "id": ds_id,
                    "latestSnapshot": {
                        "tag": "4.0.0",
                        "created": "2026-01-15T00:00:00Z",
                        "hexsha": "eabe82f1478de096d6a7670363b9088cc9584199",
                        "description": {
                            "Name": "Semantic speech fMRI including sub-00123 note",
                            "License": "CC0",
                            "Authors": ["LeBel, A.", "Huth, A."],
                            "DatasetDOI": f"doi:10.18112/openneuro.{ds_id}.v4.0.0",
                        },
                        "summary": {
                            "modalities": ["mri"],
                            "sessions": ["1", "2"],
                            "subjects": ["sub-10001", "sub-10002"],
                            "tasks": ["listening"],
                            "totalFiles": 1033,
                            "size": 157981747136,
                        },
                    },
                }
            }
        }
    if url.endswith("/dandisets/000128/"):
        return {
            "identifier": "000128",
            "most_recent_published_version": {"version": "0.220113.0400", "asset_count": 2, "size": 694004935},
            "draft_version": {"version": "draft"},
        }
    if url.endswith("/dandisets/000128/versions/0.220113.0400/"):
        return {
            "name": "MC_Maze: macaque M1/PMd spiking during delayed reaching",
            "description": "Utah array spiking dataset from NLB (no sub-99999 leaks).",
            "doi": "https://doi.org/10.48324/dandi.000128/0.220113.0400",
            "license": ["spdx:CC-BY-4.0"],
            "contributor": [{"name": "Churchland, M."}],
            "assetsSummary": {
                "numberOfSubjects": 1,
                "numberOfFiles": 2,
                "numberOfBytes": 694004935,
                "species": [{"name": "Rhesus monkey"}],
                "approach": [{"name": "electrophysiological approach"}],
                "measurementTechnique": [{"name": "spike sorting technique"}],
                "dataStandard": [{"name": "Neurodata Without Borders (NWB)"}],
            },
        }
    raise AssertionError(f"Unexpected URL in mock: {url}")


class ImporterTests(unittest.TestCase):
    def test_canonical_openneuro_and_dandi_import_passes_strict_doctor(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        tmp_path = Path(tmp.name)
        rokb = tmp_path / "research-program"
        init_rokb(rokb, dataset_name="Open Neural Commons Test")

        rec_on = fetch_openneuro_dataset("ds003020", http_get_json=_mock_http)
        self.assertEqual(rec_on["node_id"], "dataset-openneuro-ds003020")
        self.assertEqual(rec_on["commit_sha"], "eabe82f1478de096d6a7670363b9088cc9584199")
        self.assertEqual(rec_on["n_subjects"], 2)
        self.assertNotIn("sub-00123", rec_on["name"])  # PII scrubbed

        rec_da = fetch_dandi_dandiset("DANDI:000128", http_get_json=_mock_http)
        self.assertEqual(rec_da["node_id"], "dataset-dandi-000128")
        self.assertEqual(rec_da["standard"], "standard-nwb")
        self.assertIn("instrument-intracortical-spiking", rec_da["instruments"])
        self.assertNotIn("sub-99999", rec_da["description"])

        records, failures = fetch_batch(["ds003020"], ["000128"], http_get_json=_mock_http)
        self.assertFalse(failures)
        self.assertEqual(len(records), 2)

        res = import_records_into_rokb(rokb, records, custody_tier="open-public", sync=True)
        self.assertEqual(res["imported-count"], 2)
        self.assertFalse(res["sync-errors"])
        self.assertFalse(res["sync-warnings"])

        # Re-import is idempotent (no duplicate edges or nodes)
        res2 = import_records_into_rokb(rokb, records, custody_tier="open-public", sync=True)
        self.assertEqual(res2["imported-count"], 2)
        self.assertFalse(res2["sync-errors"])

        doc = run_doctor(rokb, strict=True, project_root=tmp_path)
        self.assertTrue(doc["passed"], doc["violations"])
        self.assertEqual(doc["invariants-passed"], doc["invariants-total"])


if __name__ == "__main__":
    unittest.main()
