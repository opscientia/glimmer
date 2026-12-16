"""Unit tests for Glimmer's Blacklight-inspired Synthetic-RNG / Placeholder Leak Guard."""
from __future__ import annotations

import csv
from pathlib import Path
import tempfile
import unittest

import numpy as np

from glimmer.tools.rng_guard import (
    audit_csv_for_synthetic_rng,
    audit_script_for_rng_leaks,
)


class TestRngGuard(unittest.TestCase):
    def test_upstream_ast_catches_placeholder_leak_even_when_rounded(self):
        # Exact Dec 2026 failure mode: read real mean/SD, generate RNG placeholder, round to 2 dec, export!
        leaky_code = """
import numpy as np
import pandas as pd
df = pd.read_csv("raw_micrographs.csv")
mu, sd = df["diameter_nm"].mean(), df["diameter_nm"].std()
rng = np.random.default_rng(42)
df["fig2d_placeholder"] = np.round(rng.normal(mu, sd, size=len(df)), 2)
df.to_csv("source_data_fig2d.csv", index=False)
"""
        res = audit_script_for_rng_leaks(leaky_code)
        self.assertTrue(res["flagged"])
        self.assertEqual(res["violations"][0]["code"], "UNGROUNDED_PLACEHOLDER_GENERATION")

    def test_upstream_ast_allows_clean_empirical_and_bootstrap_and_explicit_sim(self):
        clean_code = """
import numpy as np
import pandas as pd
df = pd.read_csv("raw_micrographs.csv")
rng = np.random.default_rng(0)
boot_idx = rng.integers(0, len(df), size=len(df)) if hasattr(rng, 'integers') else rng.choice(len(df), size=len(df))
out = df.iloc[boot_idx].groupby("design")["diameter_nm"].mean()
out.to_csv("summary.csv")
"""
        self.assertFalse(audit_script_for_rng_leaks(clean_code)["flagged"])

        explicit_sim = """
# glimmer:allow-simulation
import numpy as np
import pandas as pd
pd.DataFrame({"x": np.random.normal(0, 1, 100)}).to_csv("sim.csv")
"""
        self.assertFalse(audit_script_for_rng_leaks(explicit_sim)["flagged"])

    def test_downstream_tabular_catches_unrounded_rng_column_amid_real_peers(self):
        rng = np.random.default_rng(7)
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "source_data.csv"
            with p.open("w", newline="") as f:
                w = csv.writer(f)
                w.writerow(["sample_id", "measured_size_nm", "measured_intensity", "placeholder_rng"])
                for i in range(80):
                    w.writerow([
                        i + 1,
                        f"{round(18.0 + (i % 7) * 0.4, 1)}",
                        f"{round(120.0 + (i % 11) * 3.5, 2)}",
                        repr(float(rng.normal(24.5, 3.2))),
                    ])
            rep = audit_csv_for_synthetic_rng(p)
            flagged_names = {c["column"] for c in rep["flagged_columns"]}
            self.assertIn("placeholder_rng", flagged_names)
            self.assertNotIn("measured_size_nm", flagged_names)
            self.assertNotIn("measured_intensity", flagged_names)


if __name__ == "__main__":
    unittest.main()
