"""Isolated OpenArena replay. Never mix screenshot readback with timing."""
import csv
import json
from pathlib import Path
import shutil
import statistics
import subprocess
import tempfile
import time

from experiments.smoke import close, stage, viewport
from release import WORKSPACE, BUILD, environment


def replay(scene, preset, output, images):
    output.mkdir()
    print("Starting", scene, preset, flush=True)
    with tempfile.TemporaryDirectory(dir=output) as name:
        folder = Path(name)
        cmd = stage("openarena", folder, output, preset, scene, timing=not images)
        env = environment()
        env.update(OA_RT_METRICS=str(output / "frames.csv"), F3_OBSERVE=str(output / "observed.csv"))
        shutil.copyfile(BUILD/"tests/observe.addon32", folder/"observe.addon32")
        if images:
            shutil.copyfile(WORKSPACE/"openarena_offscreen_test/capture.addon32", folder/"sampling.addon32")
            env["OA_COMPARE_CAPTURE"] = str(folder)
        proc = subprocess.Popen(cmd, cwd=folder, env=env)
        try:
            deadline = time.monotonic() + 85
            while proc.poll() is None and time.monotonic() < deadline:
                viewport(proc.pid)
                time.sleep(.08)
            if proc.poll() is None:
                raise TimeoutError(scene)
        finally:
            close(proc)
            for log in ("ReShade.log", "profile/baseoa/qconsole.log", "stderr.txt", "states.csv", "poses.csv"):
                if (folder/log).exists():
                    shutil.copyfile(folder/log, output/Path(log).name)
        if proc.returncode or "Failed to compile" in (output/"ReShade.log").read_text(errors="replace"):
            raise RuntimeError(f"Replay failed: {scene} {preset} {proc.returncode}")
        with (output/"frames.csv").open() as f:
            frames = {int(r["frame"]): r for r in csv.DictReader(f)}
        with (output/"observed.csv").open() as f:
            valid = {int(r["frame"]): r for r in csv.DictReader(f) if r["valid"]=="1"}
        hybrid = preset.startswith("02")
        dh = preset.startswith(("04", "05"))
        if len(valid) < 90:
            raise RuntimeError("Not enough world frames.")
        # This game build plays demos at wall-clock speed. Verify the known final
        # pose from each recorded path instead of requiring a timedemo FPS line.
        expected = {"oa_dm1": (-568.869,839.412,50.125,.9318,.3628),
                    "oa_rpg3dm2": (1102.871,108.287,242.125,-.9064,.4223)}[scene]
        end = frames[max(valid)]
        pose = tuple(float(end[k]) for k in ("eye_x","eye_y","eye_z","forward_x","forward_y"))
        if any(abs(a-b)>.01 for a,b in zip(pose,expected)):
            raise RuntimeError(f"Replay did not reach the final pose: {pose}")
        for n, r in valid.items():
            if (int(r["f3"]) != hybrid or int(r["dh"]) != dh or int(r["enabled"]) != 1
                    or (dh and int(r["dh_denoise"]) != preset.startswith("04"))
                    or int(frames[n]["applied"]) != hybrid or int(frames[n]["screen_only"])):
                raise RuntimeError(f"Unexpected mode at frame {n}.")
        result = dict(map=scene, preset=preset, valid_frames=len(valid), readback=images, final_pose=pose)
        if images:
            candidates = sorted(p.stem.split("-")[0] for p in folder.glob("*-lit.ppm")
                                if int(p.stem.split("-")[0]) in valid)
            if len(candidates) < 3:
                raise RuntimeError("Missing comparison samples.")
            result["sample_frames"] = [candidates[len(candidates)*i//4] for i in (1, 2, 3)]
            for sample in result["sample_frames"]:
                for suffix in ("raw", "lit"):
                    shutil.copyfile(folder/f"{sample}-{suffix}.ppm", output/f"{sample}-{suffix}.ppm")
        else:
            ms = [float(frames[n]["ms"]) for n in valid]
            result.update(median_ms=statistics.median(ms), p95_ms=statistics.quantiles(ms, n=100)[94])
            result["measured_present_fps"] = 1000/statistics.mean(ms)
        (output/"summary.json").write_text(json.dumps(result, indent=2), encoding="utf8")
        print(result, flush=True)
