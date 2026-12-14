"""Offline POSTAL 2 comparison. Capture and GPU timing use separate fresh processes."""
import argparse
import csv
import ctypes
from itertools import groupby
import json
import math
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
from PIL import Image, ImageChops, ImageStat

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
import release
from experiments.smoke import close, stage, viewport, wait_ready
from experiments.performance.run import load_rows, stats, write

MODES = ("F2", "F3", "F4", "F7")
LABELS = dict(F2="Original with ReShade loaded", F3="Hybrid", F4="Matte, no specular reflection",
              F7="Screen only, voxel updates retained")


def tap(proc, hwnd, vk, seconds=.13):
    user = ctypes.windll.user32
    for msg in (0x100, 0x101):
        if proc.poll() is not None or viewport(proc.pid)!=hwnd:
            raise RuntimeError("Lost the offline POSTAL 2 viewport.")
        param = 1 | (user.MapVirtualKeyW(vk,0)<<16) | (0xC0000000 if msg==0x101 else 0)
        if not user.PostMessageW(hwnd,msg,vk,param):
            raise RuntimeError("The owned viewport did not accept input.")
        if msg==0x100:
            time.sleep(seconds)


def activate(proc,out):
    # The demo has two startup prompts. With no GL errors UE2's last log
    # block is buffered, so the marker must be checked after normal exit.
    hwnd = wait_ready(proc,out/"observed.csv")
    time.sleep(11)
    tap(proc,hwnd,32,.2)
    time.sleep(3.2)
    tap(proc,hwnd,32,.2)
    time.sleep(2)
    tap(proc,hwnd,123)  # F12 = WriteToLog
    return hwnd


def drive(cmd, game, env, out, focused, sample_ms):
    info = subprocess.STARTUPINFO()
    info.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    info.wShowWindow = 0
    if focused:
        from experiments.postal_input import Driver
    proc = subprocess.Popen(cmd,cwd=game,env=env,startupinfo=None if focused else info)
    driver = None
    try:
        if focused:
            driver = Driver(proc)
        hwnd = driver.enter() if driver else activate(proc,out)
        for mode in MODES:
            if driver:
                driver.verify()
            if mode=="F7":
                tap(proc,hwnd,114)  # select hybrid before toggling screen-only
                time.sleep(.4)
            tap(proc,hwnd,111+int(mode[1]))
            time.sleep(2.85 + sample_ms/1000)
    finally:
        close(proc)
        if driver:
            driver.restore()
        for file in ("Controls.log","ReShade.log"):
            if (game/file).is_file():
                shutil.copyfile(game/file,out/file)
    controls = (out/"Controls.log").read_text(encoding="cp1252",errors="replace")
    render = (out/"ReShade.log").read_text(errors="replace")
    events = [controls.rfind(value) for value in (
        "MapScreen0 P2Screen.Start()",": pausing game",": unpausing game","going back to PlayerWalking","NOW!")]
    valid = all(a<b for a,b in zip(events,events[1:])) and events[0]>=0
    state = dict(exit=proc.returncode,player_verified_before_sample=valid,events=events,
                 gl_errors=controls.count("OpenGL Error:"),renderer=re.findall("Running on (.+)",render),
                 resolution_verified="1280x720" in render,compile_failed="Failed to compile" in render)
    write(out/"status.json",state)
    if proc.returncode or not valid or state["gl_errors"] or not state["resolution_verified"] or state["compile_failed"]:
        raise RuntimeError(f"Invalid session {state}. Inspect {out}. For a missed startup prompt retry with --focused.")
    return state


def mode_of(o):
    if (o["dh"]!="0" or o["enabled"]!="1" or o["valid"]!="1" or o["view"]!="0"
            or int(o["seq"])!=int(o["frame"])%4096):
        return None
    if o["f3"]=="0":
        return "F2" if o["screen_only"]=="0" else None
    amp = float(o["reflection"])
    if amp==0 and o["screen_only"]=="0":
        return "F4"
    if abs(amp-.65)<.0001:
        return "F7" if o["screen_only"]=="1" else "F3"
    return None


def select_windows(out,sample_ms):
    frames = {int(r["frame"]):r for r in load_rows(out/"frames.csv")}
    observed = {int(r["frame"]):mode_of(r) for r in load_rows(out/"observed.csv")}
    depth = {int(r["frame"]):r for r in load_rows(out/"depth.csv")}
    if any(b!=a+1 for a,b in zip(frames,list(frames)[1:])):
        raise ValueError("Discontinuous frame log.")
    windows = {}
    for mode, sequence in groupby(frames,key=observed.get):
        if mode!=MODES[len(windows)]:
            continue
        ids = list(sequence)
        elapsed = 0.
        selected = []
        for n in ids:
            dt = float(frames[n]["ms"])
            if not math.isfinite(dt) or dt<=0:
                raise ValueError("Bad presentation interval.")
            elapsed += dt
            if 2000 < elapsed <= 2000+sample_ms:
                selected.append(n)
        if elapsed<2200+sample_ms or len(selected)<30:
            continue
        for n in selected:
            f = frames[n]
            if (int(f["world_draws"])<=0 or f["view"]!="0" or int(f["applied"])!=(mode!="F2")
                    or int(f["screen_only"])!=(mode=="F7") or f["pre_hud"]!="1"
                    or depth[n]["valid"]!="1" or depth[n]["width"]!="1280" or depth[n]["height"]!="720"):
                raise RuntimeError(f"{mode}: invalid world, depth or mode on frame {n}.")
        windows[mode] = selected
        if len(windows)==4:
            break
    if tuple(windows)!=MODES:
        raise RuntimeError(f"Missing complete mode windows in {out}: found {list(windows)}")
    write(out/"windows.json",windows)
    return frames,windows


def mae(a,b):
    return sum(ImageStat.Stat(ImageChops.difference(a,b)).mean)/3


def capture(raw,out,windows):
    shutil.copyfile(raw/"states.csv",out/"states.csv")
    with (out/"states.csv").open() as f:
        poses = {int(r[0]):tuple(map(float,r[5:])) for r in csv.reader(f)}
    choices = {m:sorted(set(windows[m]) & poses.keys()) for m in MODES}
    common = set.intersection(*[{poses[n] for n in ids} for ids in choices.values()])
    if not common:
        raise RuntimeError("No shared eye, camera axes and projection across all four modes.")
    # Match only raw source data, never rank F3 or comparison output quality.
    thumbs = {}
    for ids in choices.values():
        for n in ids:
            if poses[n] in common:
                with Image.open(raw/f"{n:05d}-raw.ppm") as im:
                    thumbs[n] = im.resize((320,180),Image.Resampling.BOX)
    def selection(anchor):
        def score(n):
            return mae(thumbs[anchor],thumbs[n])
        chosen = {"F2":anchor}
        for m in MODES[1:]:
            chosen[m] = min((n for n in choices[m] if poses[n]==poses[anchor]),key=score)
        return sum(score(n) for n in chosen.values()),chosen
    _,chosen = min((selection(n) for n in choices["F2"] if n in thumbs),key=lambda item:item[0])
    result = dict(frames=chosen,pose_eye_forward_right_up_projection=poses[chosen["F2"]],
                  pose_candidates={m:len(ids) for m,ids in choices.items()},raw_mae_vs_f2={},effect_mae={},
                  finish_vs_present_mae={},display_source="present")
    for mode,n in chosen.items():
        images = {}
        for name in ("raw","lit","present"):
            with Image.open(raw/f"{n:05d}-{name}.ppm") as im:
                if im.size!=(1280,720) or max(ImageStat.Stat(im).stddev)<5:
                    raise RuntimeError(f"Invalid capture {mode} {name}")
                images[name] = im.copy()
        if mode=="F2":
            original = images["raw"]
        result["raw_mae_vs_f2"][mode] = mae(original,images["raw"])
        # At finish_effects GL_BACK may still hold the input before the final blit.
        result["finish_vs_present_mae"][mode] = mae(images["lit"],images["present"])
        result["effect_mae"][mode] = mae(images["raw"],images["present"])
        images["raw"].save(out/f"{mode}-raw.png")
        images["present"].save(out/f"{mode}.png")
    write(out/"metrics.json",result)
    if result["effect_mae"]["F2"]>.05 or any(result["effect_mae"][m]<.001 for m in MODES[1:]):
        raise RuntimeError(f"Unexpected before/after outputs. Inspect {out}.")
    return result


def timing(out,frames,windows):
    gpu = {int(row["frame"]):float(row["gpu_ms"]) for row in load_rows(out/"gpu.csv")}
    modes = {}
    for mode,ids in windows.items():
        intervals = [float(frames[n]["ms"]) for n in ids]
        ms = [gpu[n] for n in ids if n in gpu and math.isfinite(gpu[n]) and gpu[n]>=0]
        if len(ms)<.90*len(ids) or (mode!="F2" and not any(ms)):
            raise RuntimeError(f"Inadequate GPU coverage in {mode}.")
        pose = [tuple(float(frames[n][k]) for k in ("eye_x","eye_y","eye_z","forward_x","forward_y","forward_z"))
                for n in ids]
        if len(set(pose))!=1:
            raise RuntimeError(f"Moving camera in {mode} timing window.")
        modes[mode] = dict(first_frame=ids[0],last_frame=ids[-1],pose=pose[0],
                           present=dict(**stats(intervals),fps=1000*len(ids)/sum(intervals)),
                           gpu=dict(**stats(ms),coverage=len(ms)/len(ids)))
    if len({m["pose"] for m in modes.values()})!=1:
        raise RuntimeError("Camera changed between timing windows.")
    write(out/"metrics.json",modes)
    return modes


def trial(args,phase):
    out = args.output/phase
    out.mkdir(parents=True)
    is_capture = phase=="capture"
    sample_ms = 2200 if is_capture else 6000
    with tempfile.TemporaryDirectory(dir=release.POSTAL/"unpacked",prefix="views-") as tmp:
        game = Path(tmp)
        cmd = stage("postal2",game,out)
        cmd.append("-forcelogflush")
        if not args.focused:
            ini = game/"F3Game.ini"
            ini.write_bytes(ini.read_bytes().replace(b"CaptureMouse=True",b"CaptureMouse=False"))
        env = release.environment()
        env.update(OA_RT_METRICS=str(out/"frames.csv"),F3_OBSERVE=str(out/"observed.csv"),
                   F3_DEPTH_LOG=str(out/"depth.csv"))
        shutil.copyfile(release.BUILD/"tests/observe.addon32",game/"observe.addon32")
        raw = game/"shots"
        if is_capture:
            raw.mkdir()
            shutil.copyfile(args.capture,game/"capture.addon32")
            env.update(OA_COMPARE_CAPTURE=str(raw),F3_COMPARE_STEP="80",F3_COMPARE_BURST="1",
                       F3_COMPARE_PRESENT="1")
        else:
            shutil.copyfile(release.BUILD/"tests/gpu.addon32",game/"gpu.addon32")
            env["F3_GPU_LOG"] = str(out/"gpu.csv")
        files = [Path(cmd[0]),game/"opengl32.dll",*game.glob("*.addon32"),game/"effects/ArenaLighting.fx",
                 *[game/name for name in ("F3Game.ini","F3User.ini","ReShade.ini","original.ini","hybrid.ini","matte.ini")]]
        write(out/"inputs.json",dict(command=cmd,focused=args.focused,sample_ms=sample_ms,warmup_ms=2000,
             hashes={p.name:release.digest(p) for p in files+[Path(__file__)]}))
        state = drive(cmd,game,env,out,args.focused,sample_ms)
        frames,windows = select_windows(out,sample_ms)
        data = capture(raw,out,windows) if is_capture else timing(out,frames,windows)
        if is_capture:
            for image in out.glob("*.png"):
                shutil.copyfile(image,args.output/image.name)
        print(phase,state,data,flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output",type=Path)
    parser.add_argument("--phase",choices=("all","capture","timing"),default="all")
    parser.add_argument("--focused",action="store_true",help="Use the existing foreground driver only for startup.")
    parser.add_argument("--capture",type=Path,default=HERE/"capture.addon32")
    args = parser.parse_args()
    args.output = args.output.resolve()
    phases = ("capture","timing") if args.phase=="all" else (args.phase,)
    if len(str(args.output))>185 or any((args.output/p).exists() for p in phases):
        parser.error("Use a new short output directory, or a missing phase.")
    if "capture" in phases and any((args.output/f"{mode}{suffix}.png").exists()
                                   for mode in MODES for suffix in ("","-raw")):
        parser.error("Existing images would be overwritten.")
    release.verify(installed=True)
    for phase in phases:
        print("Starting",phase,args.output,flush=True)
        trial(args,phase)
        summary = dict(game="POSTAL 2 Demo",scene="suburbs-demo.fuk, stationary outdoor spawn",
                       labels=LABELS,notes="GPU covers the ReShade effects interval. The engine limits FPS. "
                       "Rendered frames may differ in HUD, simulation time or animation even at equal camera poses.")
        for key in ("capture","timing"):
            path = args.output/key/"metrics.json"
            if path.exists():
                summary[key] = json.loads(path.read_text())
        write(args.output/"summary.json",summary)


if __name__=="__main__":
    main()
