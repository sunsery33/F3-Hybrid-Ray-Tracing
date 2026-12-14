"""Recompute pre-filter off-screen hits and paired display changes in the yard."""
import argparse
import hashlib
import json
from pathlib import Path
import statistics

import numpy as np


def analyze(folder, mode):
    meta = json.loads((folder / "manifest.json").read_bytes())
    if meta["runtime_shader"] != hashlib.sha256((folder / "ArenaLighting.fx").read_bytes()).hexdigest():
        raise ValueError("Unexpected diagnostic shader")
    if meta["audit"]["age_unit"] != "seconds" or meta["arguments"]["screen"] != (mode == "f7"):
        raise ValueError("Unexpected clock or mode")
    poses = np.loadtxt(folder / "poses.csv", delimiter=",")
    frames = np.loadtxt(folder / "frames.csv", delimiter=",", skiprows=1)
    np.testing.assert_array_equal(frames[:, 0], np.arange(len(frames)))
    samples = sorted(folder.glob("*.npz"))
    first = int(samples[0].stem)
    start = next(i for i in range(first - 5, first + 1) if frames[i, 9] < -.40)
    ref = poses[(poses[:, 0] < first) & (np.abs(poses[:, 15]) < .0001) & (poses[:, 21] == 1)][-1]
    last = int(samples[-1].stem)
    final = poses[poses[:, 0] == last][0]
    turn = np.degrees(np.arccos(np.clip(np.dot(ref[13:16], final[13:16]), -1, 1)))
    rows = []
    for file in samples:
        i = int(file.stem)
        pose = poses[poses[:, 0] == i][0]
        if frames[i, 11] != 1 or frames[i, 12] != int(mode == "f7") or pose[24] != i:
            raise ValueError(f"Wrong mode or unsynchronized frame at {i}")
        np.testing.assert_allclose(pose[13:16], frames[i, 7:10], atol=.0001)
        np.testing.assert_allclose(pose[1:4], ref[1:4], rtol=0, atol=.0011)
        # Presentation intervals approximate the shader clock. The adapter
        # actually gates capture at 0–.35 and 1.30–1.55 s after crossing -.40.
        seconds = frames[start + 1:i + 1, 1].sum() * .001
        stable = np.max(np.abs(pose[13:16] - final[13:16])) < .0001
        phase = "expired" if seconds > 1.2 else ("held" if stable else "turning")
        with np.load(file, allow_pickle=False) as data:
            hit = data["hit"]
            delta = data["lit"].astype(np.int16) - data["control"]
        strict = hit[..., 0] > 0
        if not np.isfinite(hit).all() or np.any(hit[..., 0] > 1.201):
            raise ValueError("Invalid cache age")
        if np.any(np.max(hit[strict, 2:], axis=1) <= 0) or np.any(hit[strict, 1] <= 0):
            raise ValueError("Expected an external cell with positive specular contribution")
        # Project only strict hits back into the last horizontal view. Keep
        # a 2% margin beyond the bottom of that frustum to reject edge cases.
        y, x = np.nonzero(strict)
        rays = np.column_stack((((x+.5)/320-1)/pose[17], (1-(y+.5)/180)/pose[18], np.ones(len(x))))
        old = rays @ pose[5:17].reshape(3,4)[:, :3] @ ref[5:17].reshape(3,4)[:, :3].T
        below = (old[:, 2] > 0) & (old[:, 1] * ref[18] < -1.02 * old[:, 2])
        brighter = (delta[strict] > 0).any(axis=1)
        rows.append(dict(frame=i, phase=phase, elapsed_present_s=float(seconds),
                         strict_hits=len(x), brighter_at_hits=int(brighter.sum()),
                         below_level_view=int(below.sum()), brighter_below=int((below & brighter).sum()),
                         whole_rgb_mae=float(np.abs(delta).mean()),
                         strict_rgb_mae=float(np.abs(delta[strict]).mean()) if len(x) else None,
                         min_delta=int(delta.min()), max_delta=int(delta.max())))
    held = [r for r in rows if r["phase"] == "held"]
    expired = [r for r in rows if r["phase"] == "expired"]
    if not held or not expired or any(r["strict_hits"] for r in expired):
        raise ValueError("Missing comparison windows or persistent expired hits")
    if mode == "f7" and any(r["strict_hits"] or r["whole_rgb_mae"] for r in rows):
        raise ValueError("Nonzero off-screen response in screen-only mode")
    if mode == "f3" and not all(r["brighter_below"] for r in held):
        raise ValueError("No visible change below the original view")
    fields = ["strict_hits", "brighter_at_hits", "below_level_view", "brighter_below", "whole_rgb_mae"]
    if mode == "f3":
        fields.append("strict_rgb_mae")
    return dict(shader=meta["shader"], diagnostic=meta["runtime_shader"], level_frame=int(ref[0]),
                turn_degrees=float(turn), level_eye=ref[1:4].tolist(), held_frames=len(held),
                expired_frames=len(expired), held_median={k:statistics.median(r[k] for r in held) for k in fields},
                rows=rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--save", action="store_true", help="Create a new summary.json, never overwrite.")
    args = parser.parse_args()
    result = {m:analyze(args.folder/m, m) for m in ("f3", "f7")}
    for key in ("shader", "diagnostic"):
        if result["f3"][key] != result["f7"][key]:
            raise ValueError("Inconsistent shader hashes")
    for mode, details in result.items():
        print(mode, details["turn_degrees"], details["held_frames"], details["held_median"])
    path = args.folder / "summary.json"
    if args.save:
        with path.open("x", encoding="utf-8") as f:
            json.dump(result, f, indent=2, allow_nan=False)
    elif json.loads(path.read_bytes()) != result:
        raise ValueError("Stored summary does not match the recorded samples")
