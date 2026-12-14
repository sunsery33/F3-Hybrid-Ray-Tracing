"""Recompute lamp, denoiser, gameplay timing and brightness summary metrics.

Usage: python tools/verify_offline.py
Requires NumPy and Pillow. No game, graphics driver or network access required.
"""

import csv
from hashlib import sha256
import json
from pathlib import Path
from statistics import mean
import sys

ROOT = Path(__file__).resolve().parents[1]
EVIDENCE = ROOT / "evidence"

# The capture scripts use sibling imports. Only their pure analysis functions
# run here. No Windows capture hooks, process launches or file writes are used.
sys.dont_write_bytecode = True
sys.path[:0] = [str(ROOT / "experiments" / d) for d in ("openarena", "ablation")]
sys.path.insert(0, str(ROOT / "tests"))
import numpy as np
import measurement
import soak_metrics
from verify import verify as verify_denoise


def check_panel(dataset, version, modes):
    folder = EVIDENCE / "panel" / dataset
    report = json.loads((folder / "metrics.json").read_bytes())
    for mode in modes:
        shader = ROOT / "core/ArenaLighting.fx"
        if dataset == "p2":
            snapshot = "openarena-v3.1" if mode == "p1" else "openarena-v3.2.1"
            shader = ROOT / "versions" / snapshot / "ArenaLighting.fx"
        if sha256(shader.read_bytes()).hexdigest() != report["sha256"][mode]:
            raise ValueError(f"Shader differs from the measured version: {shader.name} ({version}, {mode})")
    print(f"\n{version} | off-screen lamp, 640 x 360 samples, R-G threshold >= 2")
    print("mode                   IoU   coverage   hits   spill   expired hits")
    for mode, label in modes.items():
        expected = report["windows"]
        results = {}
        for stage in measurement.STAGES:
            values, signal, mask = measurement.score(folder / "samples", mode, stage)
            context = f"{version} / {label} / {stage}"
            if signal.shape != mask.shape or not np.isfinite(signal).all():
                raise ValueError(f"Invalid response image for {context}")
            reference = expected[stage][mode]
            for key, value in values.items():
                np.testing.assert_allclose(
                    value, reference[key], rtol=1e-6, atol=1e-7, equal_nan=False,
                    err_msg=f"{context} / {key}",
                )
            results[stage] = values

        # The early window is the localization experiment. Visible is a
        # positive control. The late window tests specular expiry only.
        early = results["early"]
        hits = round(early["coverage"] * early["target_pixels"])
        spill = early["detected_pixels"] - hits
        expired = results["expired"]["detected_pixels"]
        print(f"{label:<20} {early['iou']:6.3f} {early['coverage']:9.1%}"
              f" {hits:6} {spill:7} {expired:14}")
    print(f"Checked {len(modes)} modes x {len(measurement.STAGES)} windows.")


def check_gameplay():
    print("\nV3.2.1 | measured presentation intervals, not GPU pass times")
    for game in ("openarena", "postal2"):
        folder = EVIDENCE / "stability" / game
        original = json.loads((folder / "metrics.json").read_bytes())
        span = original["integrity"]
        actual = soak_metrics.analyze(folder, game, span["start"], span["end"])
        # Only the numerical frame and mode records are distributed.
        # Do not infer launch status, GL errors or depth validity from them.
        for key in ("integrity", "mode", "timing"):
            if actual[key] != original[key]:
                raise ValueError(f"{game}: {key} disagrees with the archived result")
        if not (actual["integrity"]["complete"] and actual["mode"]["independent_hybrid_verified"]):
            raise ValueError(f"{game}: frame sequence or hybrid state invalid")
        t = actual["timing"]
        print(f"{game:12} {t['samples']:5} frames, {t['seconds']:.3f} s, P95 {t['p95_ms']:.3f} ms")


def check_brightness():
    folder = EVIDENCE / "lighting"
    with (folder / "scenes.csv").open(encoding="utf-8-sig", newline="") as stream:
        counts = {r["scene"]: int(r["dark_pixels"]) for r in csv.DictReader(stream)
                  if r["scene"] != "postal"}
    with (folder / "lighting.csv").open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    baseline = json.loads((folder / "pooled.json").read_bytes())
    print("\nOpenArena | five fixed views, weighted dark-pixel mean and average P95-P5 span")
    for mode in ("base", "old", "new", "dh"):
        group = [r for r in rows if r["mode"] == mode and r["scene"] in counts]
        if len(group) != 5 or {r["scene"] for r in group} != counts.keys():
            raise ValueError(f"Incomplete map set: {mode}")
        shadow = sum(float(r["shadow"]) * counts[r["scene"]] for r in group) / sum(counts.values())
        values = {k: mean(float(r[k]) for r in group) for k in ("mean", "span", "sigma", "clip_pct")}
        values["shadow"] = shadow
        for key, value in values.items():
            np.testing.assert_allclose(value, baseline[mode][key], rtol=1e-7, equal_nan=False)
        print(f"{mode:8} dark mean {shadow:6.2f}   span {values['span']:6.2f}")


def main():
    check_panel("p2", "V3.2 (P2)", {
        "p1": "V3.1 voxel baseline",
        "new": "V3.2 surface cache",
        "f7": "V3.2 screen only",
    })
    check_panel("v33", "V3.3.0", {
        "new": "V3.3.0 hybrid",
        "f7": "V3.3.0 screen only",
    })
    print("\nV3.2 (P2) | denoising, 48 static + 60 cutoff frames per variant")
    folder = EVIDENCE / "denoise"
    verify_denoise(folder)
    stats = json.loads((folder / "metrics.json").read_bytes())["results"]
    print("variant   RGB sigma   edge width (px)   residual frames")
    for name in "ABCD":
        row = stats[name]
        print(f"{name:>4} {row['static_rgb_sigma']:14.4f}"
              f" {row['edge_10_90_width_px']:17.2f} {row['residual_frames']:17}")
    reduction = 1 - stats["D"]["static_rgb_sigma"] / stats["A"]["static_rgb_sigma"]
    print(f"Static noise reduction A to D: {reduction:.1%}")
    check_gameplay()
    check_brightness()
    print("PASS | Saved evidence agrees with the recorded metrics.")


if __name__ == "__main__":
    main()
