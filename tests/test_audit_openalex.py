"""Unit tests for `glimmer import openalex|doi` and `glimmer audit` Tier-0 integrity & citation cascades."""
from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

from glimmer.tools.audit import (
    check_text_statistics,
    import_openalex_into_rokb,
    reconstruct_openalex_abstract,
    run_tier0_audit,
)
from glimmer.tools.sync import init_rokb


class TestAuditAndOpenAlex(unittest.TestCase):
    def test_abstract_reconstruction_and_statcheck(self):
        abs_txt = reconstruct_openalex_abstract({"We": [0], "found": [1], "t(40)": [2], "=": [3], "1.20,": [4], "p": [5], "<": [6], "0.05.": [7]})
        self.assertEqual(abs_txt, "We found t(40) = 1.20, p < 0.05.")

        # Decision error caught: t(40)=1.20 has two-tailed p ~ 0.237, NOT < 0.05!
        bad_flags = check_text_statistics("Significant group effect t(40) = 1.20, p < 0.05 and impossible r(50) = 1.35.")
        codes = {f["code"] for f in bad_flags}
        self.assertIn("STATCHECK_DECISION_ERROR", codes)
        self.assertIn("IMPOSSIBLE_STATISTIC", codes)

        # Valid statistic & scientific notation p-values produce zero false-alarm flags
        good_flags = check_text_statistics(
            "Robust effect t(40) = 3.55, p = 0.001, r^2 = 0.43, p = 3.6 × 10 –63, and p = 2.4e-5."
        )
        self.assertEqual(good_flags, [])

    def test_openalex_import_and_retracted_citation_cascade(self):
        with tempfile.TemporaryDirectory() as td:
            rokb = Path(td) / "research-program"
            init_rokb(rokb, dataset_name="field-audit-test")
            works = [
                {
                    "node_id": "ref-oa-w100", "openalex_id": "W100", "doi": "10.1000/bad",
                    "url": "https://doi.org/10.1000/bad", "oa_url": "",
                    "title": "Retracted Landmark Claim", "authors": ["A. Smith"], "year": 2018,
                    "venue": "Journal X", "citekey": "smith2018_w100",
                    "cited_by_count": 420, "is_retracted": True,
                    "abstract": "We report t(50) = 1.10, p < 0.05 supporting our claim.",
                    "referenced_oa_ids": [],
                },
                {
                    "node_id": "ref-oa-w200", "openalex_id": "W200", "doi": "10.1000/citer",
                    "url": "https://doi.org/10.1000/citer", "oa_url": "https://arxiv.org/pdf/2401.00001",
                    "title": "Downstream Study Building on Retracted Work", "authors": ["B. Jones"], "year": 2023,
                    "venue": "Journal Y", "citekey": "jones2023_w200",
                    "cited_by_count": 85, "is_retracted": False,
                    "abstract": "Building on Smith (2018), we confirm F(1, 98) = 12.4, p = 0.0006.",
                    "referenced_oa_ids": ["W100"],
                },
            ]
            imp = import_openalex_into_rokb(rokb, works, sync=True)
            self.assertEqual(imp["imported-count"], 2)
            self.assertEqual(imp["internal-cites-edges"], 1)
            self.assertEqual(imp["retracted-imported"], 1)
            self.assertFalse(imp["sync-errors"])

            aud = run_tier0_audit(rokb)
            self.assertEqual(aud["papers_scanned"], 2)
            self.assertEqual(aud["retracted_count"], 1)
            self.assertEqual(len(aud["retracted_citation_cascades"]), 1)
            self.assertEqual(aud["retracted_citation_cascades"][0]["citing_node"], "ref-oa-w200")
            self.assertTrue(any(f["code"] == "STATCHECK_DECISION_ERROR" for f in aud["stat_flags"]))


if __name__ == "__main__":
    unittest.main()
