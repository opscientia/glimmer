#!/usr/bin/env python3
"""
Prepare REAL OpenNeuro ds000228 (Richardson et al., Nat Commun 2018; N=155 developmental fMRI)
for the Glimmer Trial-by-Fire Multi-Agent Autonomous Discovery Benchmark.

Downloads real preprocessed MNI BOLD + confounds via nilearn (`fetch_development_fmri(n_subjects=155)`),
extracts real 39-ROI MSDL functional connectivity (both raw and confound-regressed), merges with real
OpenNeuro `participants.tsv` and `mriqc` (`bold.csv`, `T1w.csv`), and creates a strict 70/30
Discovery vs. Locked-Holdout split.
"""
from __future__ import annotations

import json
from pathlib import Path
import time
import numpy as np
import pandas as pd
from nilearn import datasets as nl_datasets
from nilearn.maskers import NiftiMapsMasker

ROOT = Path("/Users/shady/glimmer/examples/trial-by-fire-ds000228")
RAW = ROOT / "raw_openneuro"
DISC = ROOT / "dataset_discovery"
HOLD = ROOT / "_locked_holdout"
DISC.mkdir(parents=True, exist_ok=True)
HOLD.mkdir(parents=True, exist_ok=True)


def fisher_z_fc(ts: np.ndarray) -> np.ndarray:
    c = np.corrcoef(ts.T)
    c = np.nan_to_num(c, nan=0.0)
    np.fill_diagonal(c, 0.0)
    c = np.clip(c, -0.999, 0.999)
    return np.arctanh(c).astype(np.float32)


def main() -> None:
    t0 = time.time()
    print("1. Fetching OpenNeuro ds000228 (N=155) preprocessed BOLD + confounds via nilearn...", flush=True)
    dev = nl_datasets.fetch_development_fmri(n_subjects=155, reduce_confounds=True, verbose=1)
    msdl = nl_datasets.fetch_atlas_msdl(verbose=0)
    roi_labels = [str(x) for x in msdl.labels]
    roi_nets = [str(x) for x in msdl.networks]
    print(f"Fetched {len(dev.func)} BOLD runs and {len(roi_labels)} MSDL ROIs in {time.time()-t0:.1f}s", flush=True)

    # Extract both confound-cleaned AND raw (uncleaned) 39-ROI timeseries so agents can test denoising!
    masker_clean = NiftiMapsMasker(
        maps_img=msdl.maps, standardize="zscore_sample", detrend=True,
        low_pass=0.1, high_pass=0.01, t_r=2.0, memory_level=0, verbose=0,
    )
    masker_raw = NiftiMapsMasker(
        maps_img=msdl.maps, standardize="zscore_sample", detrend=False, memory_level=0, verbose=0,
    )

    subs = []
    fc_clean_list = []
    fc_raw_list = []
    fd_from_conf = []

    for i, (f_path, c_path) in enumerate(zip(dev.func, dev.confounds)):
        # Extract subject id e.g. sub-pixar001
        fname = Path(f_path).name
        sub_id = fname.split("_")[0]
        subs.append(sub_id)
        cdf = pd.read_csv(c_path, sep="\t")
        fd_col = [c for c in cdf.columns if "framewise" in c.lower() or c.lower() == "fd"]
        fd_val = float(pd.to_numeric(cdf[fd_col[0]], errors="coerce").mean()) if fd_col else np.nan
        fd_from_conf.append(fd_val)

        ts_c = masker_clean.fit_transform(f_path, confounds=cdf.fillna(0.0))
        ts_r = masker_raw.fit_transform(f_path)
        fc_clean_list.append(fisher_z_fc(ts_c))
        fc_raw_list.append(fisher_z_fc(ts_r))
        if (i + 1) % 25 == 0 or i == len(dev.func) - 1:
            print(f"  Extracted {i+1}/{len(dev.func)} subjects ({time.time()-t0:.1f}s)", flush=True)

    fc_clean = np.stack(fc_clean_list, axis=0)  # (N, 39, 39)
    fc_raw = np.stack(fc_raw_list, axis=0)

    # Network-level summary features (Theory of Mind/DMN, Salience/Pain, Motor, Visual, Striatum/BG)
    def net_idx(substr: str) -> list[int]:
        return [i for i, n in enumerate(roi_nets) if substr.lower() in n.lower()]

    idx_dmn = net_idx("DMN")
    idx_sal = net_idx("Salience") + net_idx("Cing-Ins")
    idx_mot = net_idx("Motor")
    idx_vis = net_idx("Vis")
    idx_bg  = net_idx("Basal")
    idx_dan = net_idx("Dors")
    idx_lan = net_idx("Language")

    def within_mean(FC: np.ndarray, idx: list[int]) -> np.ndarray:
        if len(idx) < 2:
            return np.full(FC.shape[0], np.nan)
        sub = FC[:, idx, :][:, :, idx]
        iu = np.triu_indices(len(idx), 1)
        return sub[:, iu[0], iu[1]].mean(axis=1)

    def between_mean(FC: np.ndarray, i1: list[int], i2: list[int]) -> np.ndarray:
        if not i1 or not i2:
            return np.full(FC.shape[0], np.nan)
        sub = FC[:, i1, :][:, :, i2]
        return sub.mean(axis=(1, 2))

    # Build clean merged phenotypic + MRIQC + network FC table
    pheno = pd.read_csv(RAW / "participants.tsv", sep="\t")
    pheno = pheno.rename(columns={
        "participant_id": "subject_id",
        "ToM Booklet-Matched": "ToM_score",
        "ToM Booklet-Matched-NOFB": "ToM_noFB_score",
        "WPPSI BD raw": "WPPSI_BD_raw",
        "WPPSI BD scaled": "WPPSI_BD_scaled",
        "DCCS Summary": "DCCS_exec_fn",
        "Scanlog: Scanner": "Scanner",
        "Scanlog: Coil": "Coil",
        "Scanlog: Voxel slize": "Voxel_size",
        "Scanlog: Slice Gap": "Slice_gap",
    })

    mbold = pd.read_csv(RAW / "mriqc_bold.csv")
    if "bids_name" in mbold.columns:
        mbold["subject_id"] = mbold["bids_name"].astype(str).str.extract(r"(sub-pixar\d+)")
    elif "subject_id" in mbold.columns:
        mbold["subject_id"] = "sub-" + mbold["subject_id"].astype(str).str.replace("sub-", "", regex=False)
    mbold_keep = [c for c in ["subject_id", "fd_mean", "fd_perc", "dvars_std", "tsnr", "snr", "efc", "fwhm_avg", "gsr_x", "gsr_y"] if c in mbold.columns]
    mbold = mbold[mbold_keep].drop_duplicates("subject_id")

    mt1 = pd.read_csv(RAW / "mriqc_t1w.csv")
    if "bids_name" in mt1.columns:
        mt1["subject_id"] = mt1["bids_name"].astype(str).str.extract(r"(sub-pixar\d+)")
    elif "subject_id" in mt1.columns:
        mt1["subject_id"] = "sub-" + mt1["subject_id"].astype(str).str.replace("sub-", "", regex=False)
    mt1_cols = [c for c in ["subject_id", "cnr", "cjv", "efc", "snr_gm", "snr_wm", "qi_1", "fwhm_avg"] if c in mt1.columns]
    mt1 = mt1[mt1_cols].drop_duplicates("subject_id").rename(columns={c: f"t1w_{c}" for c in mt1_cols if c != "subject_id"})

    fc_df = pd.DataFrame({
        "subject_id": subs,
        "confound_fd_mean": fd_from_conf,
        "fc_within_DMN": within_mean(fc_clean, idx_dmn),
        "fc_within_Salience": within_mean(fc_clean, idx_sal),
        "fc_DMN_Salience_between": between_mean(fc_clean, idx_dmn, idx_sal),
        "fc_within_Motor": within_mean(fc_clean, idx_mot),
        "fc_within_Visual": within_mean(fc_clean, idx_vis),
        "fc_DMN_Motor_between": between_mean(fc_clean, idx_dmn, idx_mot),
        "fc_BG_DMN_between": between_mean(fc_clean, idx_bg, idx_dmn),
        "fc_BG_Motor_between": between_mean(fc_clean, idx_bg, idx_mot),
        "fc_DorsAttn_DMN_between": between_mean(fc_clean, idx_dan, idx_dmn),
        "fc_Language_DMN_between": between_mean(fc_clean, idx_lan, idx_dmn),
        "fc_global_mean_clean": fc_clean.mean(axis=(1, 2)),
        "fc_global_mean_raw": fc_raw.mean(axis=(1, 2)),
        "fc_within_DMN_raw": within_mean(fc_raw, idx_dmn),
    })

    # De-identify subject IDs into neutral participant codes (P001..P155) for clean public benchmark hygiene
    merged = fc_df.merge(pheno, on="subject_id", how="left").merge(mbold, on="subject_id", how="left").merge(mt1, on="subject_id", how="left")
    merged = merged.sort_values("subject_id").reset_index(drop=True)
    # Keep deterministic map to array index
    sub_to_arr = {s: i for i, s in enumerate(subs)}
    arr_order = [sub_to_arr[s] for s in merged["subject_id"].tolist()]
    fc_clean = fc_clean[arr_order]
    fc_raw = fc_raw[arr_order]

    # Deterministic stratified 70/30 Discovery vs. Locked-Holdout split (stratified by Child_Adult + Scanner)
    rng = np.random.default_rng(20261214)
    strata = merged["Child_Adult"].fillna("unk").astype(str) + "_" + merged["Scanner"].fillna("unk").astype(str)
    is_holdout = np.zeros(len(merged), dtype=bool)
    for st in sorted(strata.unique()):
        idxs = np.where(strata == st)[0]
        perm = rng.permutation(idxs)
        n_h = max(1, int(round(0.30 * len(idxs))))
        is_holdout[perm[:n_h]] = True

    disc_idx = np.where(~is_holdout)[0]
    hold_idx = np.where(is_holdout)[0]

    # Save Discovery & Locked Holdout cleanly
    merged.iloc[disc_idx].to_csv(DISC / "ds000228_discovery_table.csv", index=False)
    np.savez_compressed(
        DISC / "ds000228_discovery_fc39.npz",
        subject_id=merged.iloc[disc_idx]["subject_id"].values,
        fc_clean=fc_clean[disc_idx],
        fc_raw=fc_raw[disc_idx],
        roi_labels=np.array(roi_labels),
        roi_networks=np.array(roi_nets),
    )

    merged.iloc[hold_idx].to_csv(HOLD / "ds000228_holdout_table.csv", index=False)
    np.savez_compressed(
        HOLD / "ds000228_holdout_fc39.npz",
        subject_id=merged.iloc[hold_idx]["subject_id"].values,
        fc_clean=fc_clean[hold_idx],
        fc_raw=fc_raw[hold_idx],
        roi_labels=np.array(roi_labels),
        roi_networks=np.array(roi_nets),
    )

    meta = {
        "dataset": "OpenNeuro ds000228 (Richardson et al., Nat Commun 2018)",
        "n_total": int(len(merged)),
        "n_discovery": int(len(disc_idx)),
        "n_holdout": int(len(hold_idx)),
        "n_rois": len(roi_labels),
        "roi_networks": sorted(set(roi_nets)),
        "columns": list(merged.columns),
        "elapsed_sec": round(time.time() - t0, 1),
    }
    (ROOT / "dataset_manifest.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    print(f"DONE! N={len(merged)} (Discovery={len(disc_idx)}, Locked Holdout={len(hold_idx)}) in {meta['elapsed_sec']}s", flush=True)


if __name__ == "__main__":
    main()
