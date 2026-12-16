"""Unit tests for dotted/range `glimmer query`, `--sort`, BIDS schema export, and OpenNeuro BIDS metadata."""
from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

import yaml

from glimmer.tools.importers import fetch_openneuro_dataset, import_records_into_rokb
from glimmer.tools.query import export_json_schema, query_nodes
from glimmer.tools.sync import init_rokb


class TestQueryAndSchema(unittest.TestCase):
    def test_dotted_range_query_sort_and_bids_import(self):
        def _fake_http(url, payload=None, timeout=20.0):
            ds_id = payload["variables"]["id"]
            if ds_id == "ds000228":
                return {"data": {"dataset": {"id": ds_id, "latestSnapshot": {
                    "tag": "1.1.0", "created": "2020-01-01", "hexsha": "a" * 40,
                    "description": {"Name": "Pixar Developmental", "License": "CC0", "DatasetDOI": "10.18112/openneuro.ds000228.v1.1.0"},
                    "summary": {"modalities": ["MRI"], "secondaryModalities": ["T1w", "bold"], "sessions": [], "subjects": [f"s{i}" for i in range(155)], "tasks": ["pixar"], "totalFiles": 1200, "size": 9000000, "dataProcessed": True},
                }}}}
            return {"data": {"dataset": {"id": ds_id, "latestSnapshot": {
                "tag": "1.0.0", "created": "2021-01-01", "hexsha": "b" * 40,
                "description": {"Name": "Multimodal Youth", "License": "CC0", "DatasetDOI": "10.18112/openneuro.ds000999.v1.0.0"},
                "summary": {"modalities": ["MRI"], "secondaryModalities": ["T1w", "bold", "dwi"], "sessions": ["ses-1", "ses-2"], "subjects": [f"s{i}" for i in range(240)], "tasks": ["rest", "gonogo"], "totalFiles": 4000, "size": 45000000, "dataProcessed": False},
            }}}}

        with tempfile.TemporaryDirectory() as td:
            rokb = Path(td) / "research-program"
            init_rokb(rokb, dataset_name="bids-query-test")
            r1 = fetch_openneuro_dataset("ds000228", http_get_json=_fake_http)
            r2 = fetch_openneuro_dataset("ds000999", http_get_json=_fake_http)
            import_records_into_rokb(rokb, [r1, r2], sync=True)

            # Dotted numeric range + descending sort
            res_all = query_nodes(
                rokb,
                node_types=["dataset"],
                field_exprs=["metrics.n_subjects>=100"],
                sort_by="metrics.n_subjects",
                desc=True,
            )
            self.assertEqual([n["id"] for n in res_all["nodes"]], ["dataset-openneuro-ds000999", "dataset-openneuro-ds000228"])
            self.assertEqual(res_all["nodes"][0]["sort-value"], 240)

            # Filter by BIDS secondary modality (dwi) + task (rest) + longitudinal sessions (>=2)
            res_dwi = query_nodes(
                rokb,
                node_types=["dataset"],
                field_exprs=["bids.secondary_modalities~=dwi", "bids.tasks~=rest", "bids.n_sessions>=2"],
            )
            self.assertEqual([n["id"] for n in res_dwi["nodes"]], ["dataset-openneuro-ds000999"])

            # Exclusion (!=) filter
            res_no_pixar = query_nodes(
                rokb,
                node_types=["dataset"],
                field_exprs=["bids.tasks!=pixar"],
            )
            self.assertEqual([n["id"] for n in res_no_pixar["nodes"]], ["dataset-openneuro-ds000999"])

    def test_json_schema_export_core_and_neuroimaging_profile(self):
        schema = export_json_schema(domain="neuroimaging", node_type="dataset")
        self.assertEqual(schema["$schema"], "https://json-schema.org/draft/2020-12/schema")
        self.assertIn("dataset", schema["$defs"])
        props = schema["$defs"]["dataset"]["properties"]
        self.assertIn("bids", props)
        self.assertIn("tasks", props["bids"]["properties"])
        self.assertIn("pid", props)
        self.assertIn(">=", schema["x-glimmer-query-operators"])


if __name__ == "__main__":
    unittest.main()
