"""Build the calibrated OpenArena floor comparison from completed offline runs."""
import argparse
import csv
import hashlib
import json
from pathlib import Path
import subprocess
import sys


PROJECT = Path(__file__).resolve().parents[2]
try:
    import numpy as np
    from PIL import Image, ImageDraw, ImageFont
except ModuleNotFoundError:
    python = PROJECT.parent / "dlss5_stereo_pilot/.venv/Scripts/python.exe"
    if __name__ != "__main__" or not python.is_file() or python.resolve() == Path(sys.executable).resolve():
        raise
    raise SystemExit(subprocess.call([str(python), "-B", str(Path(__file__).resolve()), *sys.argv[1:]]))

sys.path.insert(0, str(PROJECT / "experiments/openarena"))
import measurement as panel

MODES = {"new": "F3   /   Hybrid", "dh": "F4   /   DH Play", "f7": "F7   /   Screen only"}
SHOWN = ("early", "expired")
FLOOR = (224, 61, 416, 169)
SOURCE = (204, 224, 436, 356)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def inspect_run(base, mode, lamp, spec):
    key = f"{mode}_{lamp}_{spec}"
    records = json.loads((base / "samples" / (key + ".json")).read_bytes())
    run = base / key
    with (run / "frames.csv").open() as f:
        frames = {int(r["frame"]): r for r in csv.DictReader(f)}
    with (run / "states.csv").open() as f:
        states = {int(r[0]): tuple(map(int, r[1:4])) for r in csv.reader(f)}
    poses = np.loadtxt(run / "poses.csv", delimiter=",", ndmin=2)
    tilt, groups = panel.groups(poses[poses[:, 21] > .5], frames)
    time = np.cumsum([float(frames[i]["ms"]) for i in range(max(frames)+1)]) / 1000
    run_data = {}
    for stage, rows in groups.items():
        ids = rows[:, 0].astype(int)
        mid = rows[len(rows)//2]
        sample = records[stage]
        if len(ids) < 4 or ids.tolist() != sample["sample_frames"] or int(mid[0]) != sample["frame"]:
            raise ValueError(f"Unexpected samples in {key}/{stage}")
        np.testing.assert_allclose(mid[[1,2,3,13,14,15]], sample["pose"], rtol=0, atol=1e-7)
        for row in rows:
            i = int(row[0])
            panel.check_state(row, frames[i], states[i], mode, spec)
        data = run_data[stage] = dict(count=len(ids), frame=int(mid[0]), camera=mid[1:19].tolist(),
                                        first_sequence=int(rows[0,24]))
        if stage == "warm":
            continue
        world, _, truth, _ = panel.geometry(stage == "visible")
        y, x = np.nonzero(truth)
        shift = 0.
        for row in rows:
            u, v, valid = panel.project(row, world[truth])
            if not valid.all():
                raise ValueError("Clipped target")
            shift = max(shift, float(np.hypot(u-x, v-y).max()))
        data["max_displacement_px"] = shift
        if stage in panel.RANGES:
            seconds = time[ids] - time[tilt]
            data["seconds"] = [float(seconds[0]), float(seconds[-1])]
            data["midpoint_seconds"] = float(seconds[len(ids)//2])
            if "seconds_since_tilt" in sample:
                np.testing.assert_allclose(data["seconds"], sample["seconds_since_tilt"], atol=.0001)
    return key, run_data


def evaluate(base):
    source = json.loads((base / "metrics.json").read_bytes())
    inputs = json.loads((base / "inputs.json").read_bytes())
    if inputs["sha256"]["openarena_offscreen_test/offscreen-room.pk3"] != (
            "6d300ab5e1ec2f7c5d606a3a0913dc03a9edbf348b1fe304c7135d76cc09b2c4"):
        raise ValueError("Unrecognized panel geometry")
    paths = {"new": "F3_Project/core/ArenaLighting.fx", "dh": "openarena_gi_comparison/Play/rt_shaders/dh_uber_rt.fx"}
    for mode in MODES:
        if source["sha256"][mode] != inputs["sha256"][paths["new" if mode == "f7" else mode]]:
            raise ValueError("Inconsistent shader version")
    runs = dict(inspect_run(base, m, lamp, s) for m in MODES for lamp in ("on", "off") for s in (1,0))
    files, pictures = {}, {}
    for stage in ("warm", *SHOWN, "visible"):
        for m in MODES:
            for kind in ("raw", "lit"):
                path = base / "samples" / f"{m}-{stage}-{kind}.png"
                with Image.open(path) as im:
                    if im.size != (640, 360) or im.mode != "RGB":
                        raise ValueError("Unexpected readback format")
                    pictures[m,stage,kind] = im.copy()
                files[path.name] = sha(path)
    checks, windows = {}, {}
    for stage in ("warm", *panel.STAGES):
        records = [r[stage] for r in runs.values()]
        cameras = [runs[m+"_on_1"][stage]["camera"] for m in MODES]
        check = checks[stage] = dict(max_camera_difference=float(np.ptp(cameras,axis=0).max()),
                                     sample_counts=sorted({r["count"] for r in records}))
        if stage != "middle":
            raw = np.stack([np.asarray(pictures[m,stage,"raw"],dtype="i2") for m in MODES])
            check["input_max_channel_difference"] = int(np.ptp(raw,axis=0).max())
            check["inputs_identical"] = check["input_max_channel_difference"] == 0
            check["same_view"] = check["max_camera_difference"] <= .00001 and check["inputs_identical"]
            if stage in SHOWN and not check["same_view"]:
                raise ValueError(f"Unmatched images for {stage}")
        if stage == "warm":
            continue
        check["max_projected_shift_px"] = max(r["max_displacement_px"] for r in records)
        if stage in panel.RANGES:
            starts, ends = np.asarray([r["seconds"] for r in records]).T
            check["shared_seconds"] = [float(max(starts)), float(min(ends))]
            check["midpoint_spread_seconds"] = float(np.ptp([r["midpoint_seconds"] for r in records]))
            check["aligned"] = bool(max(starts)<min(ends) and max(np.ptp(starts),np.ptp(ends),
                                  check["midpoint_spread_seconds"]) <= .1 and check["max_projected_shift_px"] <= .5)
            if stage in SHOWN and not check["aligned"]:
                raise ValueError(f"Unmatched measurement windows for {stage}")
        scores = windows[stage] = {}
        for m in MODES:
            score, signal, truth = panel.score(base / "samples",m,stage)
            for field, value in score.items():
                np.testing.assert_allclose(source["windows"][stage][m][field], value, rtol=1e-6, atol=1e-7)
            hits = int((signal[truth] >= 2).sum())
            scores[m] = dict(**score, target_detections=hits, outside_detections=score["detected_pixels"]-hits)
    report = dict(run=base.parent.name, shader_sha256=source["sha256"], inputs_sha256=sha(base/"inputs.json"),
                  metrics_sha256=sha(base/"metrics.json"), sample_png_sha256=files,
                  modes=MODES, rendering_size=source["rendering_size"], readback_size=[640,360],
                  floor_crop_xyxy=FLOOR, source_crop_xyxy=SOURCE,
                  original="F3 pre-effect game input. No separate F2 replay or score.",
                  picture="Lamp on, reflections on. Midpoint frame for each window. Floor crops use 2x nearest-neighbor replication without color edits.",
                  measurements=source["measurement"], capture_step=inputs["capture_step_frames"],
                  interpretation="Each condition has an independent replay. Sampling phases may differ. Coverage uses a temporal mean map. Visible is a functional control only. No saved middle-window screenshots.",
                  camera="Eye, right, up, forward (four floats each), then two focal scales. Same-view checks compare lamp-on midpoints and full raw frames. Projected shift uses every recorded condition.",
                  verified_modes_and_samples=True, runs=runs, checks=checks, windows=windows)
    return report, pictures


def draw(report, images):
    canvas = Image.new("RGB",(1664,1000),"#101A25")
    d = ImageDraw.Draw(canvas)
    white, muted, mint = "#F4F8FC", "#AEC2D5", "#76E4CD"
    def label(x,y,value,size,color=white,bold=False):
        font = ImageFont.truetype("C:/Windows/Fonts/"+("segoeuib" if bold else "segoeui")+".ttf",size)
        d.text((x,y),value,font=font,fill=color)
    label(40,19,"OPENARENA     /     MIRROR TEST",19,mint,True)
    label(38,47,"Does the floor still reflect a panel outside the view?",41,white,True)
    label(40,112,"The camera looks up at a red panel, then turns down to a patch of floor that was out of view.",23,muted)
    label(1195,53,"Before the turn",20,white,True)
    label(1195,85,"Game input",19,muted)
    canvas.paste(images["new","warm","raw"].crop(SOURCE),(1392,16))
    d.line((40,169,1624,169),"#344757",2)
    for j, title in enumerate(("Game input",*MODES.values())):
        label(40+400*j,184,title,27,mint if j == 1 else white,True)
    for stage,y,title in (("early",242,"Shortly after the turn"),("expired",575,"After cache expiry")):
        label(40,y,title,23,white,True)
        centers = [report["runs"][m+"_on_1"][stage]["midpoint_seconds"] for m in MODES]
        label(430,y+2,f"Frames shown at {min(centers):.3f}–{max(centers):.3f} s after the camera faces down",21,muted)
        for j,m in enumerate((None,*MODES)):
            x = 40+400*j
            image = images[m or "new",stage,"lit" if m else "raw"]
            canvas.paste(image.crop(FLOOR).resize((384,216), Image.Resampling.NEAREST),(x,y+43))
            if m:
                score = report["windows"][stage][m]
                caption = f"R−G   {score['inside_red']:.2f}     /     Coverage   {score['coverage']:.0%}"
            else:
                caption = "Before effects   /   F2 reference"
            label(x,y+269,caption,21,mint if j==1 else muted,j==1)
    d.line((40,894,1624,894),"#344757",2)
    label(40,910,"The floor crops use identical camera poses and input pixels. Each pixel is shown at 2× with its original RGB values. The input comes from the F3 run.",20)
    label(40,947,"Values use four replays per mode. R−G measures the isolated red reflection in the projected target. Coverage counts target pixels at or above 2 levels.",20,muted)
    return canvas


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("panel",type=Path)
    parser.add_argument("output",type=Path)
    args = parser.parse_args()
    base, out = args.panel.resolve(), args.output.resolve()
    if out.is_relative_to(base) or any((out/name).exists() for name in ("panel.png","panel.json")):
        parser.error("Choose an unused destination outside the capture folder.")
    report, pictures = evaluate(base)
    canvas = draw(report, pictures)
    out.mkdir(exist_ok=True,parents=True)
    with (out/"panel.png").open("xb") as stream:
        canvas.save(stream,format="PNG")
    report["figure_sha256"] = sha(out/"panel.png")
    with (out/"panel.json").open("x",encoding="utf8") as stream:
        json.dump(report,stream,indent=2,allow_nan=False)
    print(json.dumps(report["checks"],indent=2))


if __name__=="__main__":
    main()
