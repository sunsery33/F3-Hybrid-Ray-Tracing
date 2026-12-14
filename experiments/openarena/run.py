"""OpenArena offline lamp test. Use --dry-run to check inputs without launching."""
import argparse
import ctypes
from ctypes import wintypes
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time

import numpy as np
from PIL import Image, ImageDraw, ImageFont

import measurement


HERE = Path(__file__).resolve().parent
PROJECT = HERE.parents[1]
WORKSPACE = PROJECT.parent
GAME = WORKSPACE / "openarena_gi_comparison/Game"
PLAY = WORKSPACE / "openarena_gi_comparison/Play"
ROOM = WORKSPACE / "openarena_offscreen_test"
PRESETS = PROJECT / "presets/openarena"
ADAPTER = PROJECT / "runtime/build/openarena/camera.addon32"
CORE = PROJECT / "core/ArenaLighting.fx"
OLD = PROJECT / "versions/openarena-v2/ArenaLighting.fx"
P1 = PROJECT / "versions/openarena-v3.1/ArenaLighting.fx"
DH = PLAY / "rt_shaders/dh_uber_rt.fx"
SHADERS = {"new": CORE, "p1": P1, "f7": CORE, "old": OLD, "dh": DH}
LABELS = {"new": "F3 P2", "p1": "F3 P1", "f7": "F7 screen only", "old": "F3 V2", "dh": "F4 DH"}
LIBRARIES = ("openarena.exe", "opengl32.dll", "SDL.dll", "SDL2.dll", "SDL3.dll",
             "libogg-0.dll", "libvorbis-0.dll", "libvorbisfile-3.dll")
SETTINGS = dict(r_fullscreen=0, r_mode=-1, r_customwidth=1280, r_customheight=720,
                r_ignorehwgamma=1, r_gamma=1, r_swapInterval=0, net_enabled=0, sv_pure=0,
                sv_public=0, in_mouse=0, s_initsound=0, com_introplayed=1, logfile=2,
                com_maxfps=0, cg_draw2D=0, cg_drawGun=0, r_picmip=0, r_overBrightBits=0,
                r_mapOverBrightBits=0, r_dynamiclight=0, r_flares=0)
ROUTE = """set bot_enable 0
set cg_draw2D 0
set cg_drawGun 0
set cg_drawCrosshair 0
set cg_bobup 0
set cg_bobpitch 0
set cg_bobroll 0
set cg_fov 110
devmap panel_{lamp}
wait 180
set fixedtime 16
set cl_pitchspeed 900
+lookup
wait 110
-lookup
wait 200
set com_maxfps 125
+lookdown
wait 180
-lookdown
wait 460
set com_maxfps 0
setviewpos -550 0 55 0
wait 400
quit
"""


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def inputs(modes):
    files = [CORE, ADAPTER, DH, PLAY / "rt_shaders/ReShade.fxh", ROOM / "capture.addon32",
             ROOM / "offscreen-room.pk3", GAME / "rt_shaders/dh_rt_noise.png",
             GAME / "rt_shaders/dh_bluenoise.png", PRESETS / "ReShade.ini",
             PRESETS / "02-Hybrid.ini", PRESETS / "04-DH-Play.ini",
             HERE / "run.py", HERE / "measurement.py"]
    if "old" in modes:
        files.append(OLD)
    if "p1" in modes:
        files.append(P1)
    files.extend(PLAY / name for name in LIBRARIES)
    hashes = {file.relative_to(WORKSPACE).as_posix(): digest(file) for file in files}
    if not (GAME / "baseoa/pak0.pk3").is_file():
        raise FileNotFoundError(GAME / "baseoa/pak0.pk3")
    if digest(ROOM / "offscreen-room.pk3") != "6d300ab5e1ec2f7c5d606a3a0913dc03a9edbf348b1fe304c7135d76cc09b2c4":
        raise ValueError("Calibration map does not match the analytical panel geometry.")
    if measurement.geometry(False)[2].sum() != 2717:
        raise ValueError("Calibration mask changed.")
    return {"modes": modes, "sha256": hashes, "settings": SETTINGS, "route": ROUTE,
            "window_frames": measurement.RANGES, "capture_step_frames": 6}


def prepare(folder, mode, lamp, specular):
    runtime = folder / "runtime"
    shaders = runtime / "rt_shaders"
    shaders.mkdir(parents=True)
    for name in LIBRARIES:
        shutil.copyfile(PLAY / name, runtime / name)
    shutil.copyfile(ADAPTER, runtime / "camera.addon32")
    shutil.copyfile(ROOM / "capture.addon32", runtime / "probe.addon32")
    shutil.copyfile(DH, shaders / DH.name)
    shutil.copyfile(PLAY / "rt_shaders/ReShade.fxh", shaders / "ReShade.fxh")
    shutil.copyfile(SHADERS[mode] if mode in ("old","p1") else CORE, shaders / "ArenaLighting.fx")
    if mode == "dh":
        preset = (PRESETS / "04-DH-Play.ini").read_text(encoding="utf-8-sig")
        if preset.count("bSSR=1") != 1:
            raise ValueError("Expected the F4 preset to enable bSSR.")
        if not specular:
            preset = preset.replace("bSSR=1", "bSSR=0")
    else:
        preset = (PRESETS / "02-Hybrid.ini").read_text(encoding="utf-8-sig")
        if not specular:
            preset += "\n[ArenaLighting.fx]\nReflectionAmount=0\n"
    (runtime / "active.ini").write_text(preset, encoding="utf-8")
    config = (PRESETS / "ReShade.ini").read_text(encoding="utf-8-sig")
    overrides = {"PresetPath": r".\active.ini", "StartupPresetPath": r".\active.ini",
                 "PresetShortcutPaths": "", "PresetShortcutKeys": "", "ShowFPS": "0",
                 "IntermediateCachePath": str(runtime / "cache"), "NoEffectCache": "1",
                 "EffectSearchPaths": r".\rt_shaders", "TextureSearchPaths": str(GAME / "rt_shaders"),
                 "SavePath": str(folder)}
    lines = []
    for line in config.splitlines():
        key = line.partition("=")[0]
        lines.append(f"{key}={overrides[key]}" if key in overrides else line)
    (runtime / "ReShade.ini").write_text("\n".join(lines) + "\n", encoding="utf-8")
    base = folder / "profile/baseoa"
    base.mkdir(parents=True)
    shutil.copyfile(ROOM / "offscreen-room.pk3", base / "zz_offscreen.pk3")
    (base / "test.cfg").write_text(ROUTE.format(lamp=lamp), encoding="ascii")


def viewport(pid):
    """Only address the SDL window and startup dialog owned by this replay."""
    user = ctypes.windll.user32
    handles = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def visit(hwnd, unused):
        owner = wintypes.DWORD()
        user.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid:
            title, cls = ctypes.create_unicode_buffer(256), ctypes.create_unicode_buffer(256)
            user.GetWindowTextW(hwnd, title, 256)
            user.GetClassNameW(hwnd, cls, 256)
            if title.value == "Abnormal Exit" and cls.value == "#32770":
                user.PostMessageW(hwnd, 0x111, 7, 0)
            if title.value == "OpenArena" and cls.value == "SDL_app":
                handles.append(hwnd)
        return True

    user.EnumWindows(visit, 0)
    return handles[0] if len(handles) == 1 else None


def launch(folder, mode):
    runtime = folder / "runtime"
    temp = folder / "temp"
    temp.mkdir()
    settings = dict(fs_basepath=str(GAME), fs_homepath=str(folder / "profile"), **SETTINGS)
    cmd = [str(runtime / "openarena.exe")]
    for key, value in settings.items():
        cmd.extend(["+set", key, str(value)])
    env = dict(os.environ, OA_RT_METRICS=str(folder / "frames.csv"), OA_COMPARE_CAPTURE=str(folder),
               F3_TIME_LOG=str(folder / "clock.csv"),
               SDL_MOUSE_RELATIVE_MODE_WARP="0", SDL12COMPAT_USE_GAME_CONTROLLERS="0",
               TEMP=str(temp), TMP=str(temp))
    for key in ("F3_SCREEN","F3_GPU_LOG","F3_GRID_LOG","F3_OBSERVE"):
        env.pop(key,None)
    info = subprocess.STARTUPINFO()
    info.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    info.wShowWindow = 0
    with subprocess.Popen(cmd + ["+exec", "test.cfg"], cwd=runtime, env=env, startupinfo=info) as process:
        try:
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline and process.poll() is None:
                window = viewport(process.pid)
                if (folder / "poses.csv").exists() and window:
                    if mode == "f7":
                        user = ctypes.windll.user32
                        user.PostMessageW(window, 0x100, 118, 1)
                        time.sleep(.1)
                        user.PostMessageW(window, 0x101, 118, 0xC0000001)
                    break
                time.sleep(.05)
            process.wait(timeout=100)
        finally:
            if process.poll() is None:
                process.terminate()
                process.wait()
    log = (runtime / "ReShade.log").read_text(errors="replace")
    if process.returncode or "Failed to compile" in log or not (folder / "poses.csv").exists():
        raise RuntimeError(f"OpenArena capture failed, exit code {process.returncode}.")


def run_case(output, mode, lamp, specular):
    label = f"{mode}_{lamp}_{int(specular)}"
    print("Starting", label, flush=True)
    logs = output / label
    logs.mkdir()
    with tempfile.TemporaryDirectory(dir=output, prefix="capture-") as scratch:
        folder = Path(scratch)
        prepare(folder, mode, lamp, specular)
        try:
            launch(folder, mode)
            measurement.analyze(folder, mode, lamp, specular, output / "samples")
        finally:
            for name in ("frames.csv", "poses.csv", "states.csv", "clock.csv", "runtime/ReShade.log",
                         "runtime/active.ini", "profile/baseoa/test.cfg"):
                path = folder / name
                if path.is_file():
                    shutil.copyfile(path, logs / path.name)


def summarize(output, modes):
    samples = output / "samples"
    windows = {stage: {} for stage in measurement.STAGES}
    board = Image.new("RGB", (330*len(modes), 458), "#101922")
    draw = ImageDraw.Draw(board)
    font = ImageFont.truetype("C:/Windows/Fonts/segoeui.ttf", 17)
    for i, mode in enumerate(modes):
        x = i*330 + 12
        for stage in windows:
            metrics, signal, truth = measurement.score(samples, mode, stage)
            windows[stage][mode] = metrics
            if stage != "early":
                continue
            heat = np.clip(signal / 24, 0, 1)
            rgb = np.rint(np.stack([250*heat, 160*heat, 40*heat], axis=2)).astype("u1")
            edge = truth.copy()
            edge[1:-1, 1:-1] &= ~(truth[2:,1:-1] & truth[:-2,1:-1] & truth[1:-1,2:] & truth[1:-1,:-2])
            rgb[edge] = [40,183,190]
            draw.text((x, 8), LABELS[mode], font=font)
            crop = (185, 52, 455, 194)
            with Image.open(samples / f"{mode}-early-lit.png") as view:
                board.paste(view.crop(crop).resize((306,161), Image.Resampling.NEAREST), (x, 39))
            board.paste(Image.fromarray(rgb).crop(crop).resize((306,161), Image.Resampling.NEAREST), (x, 212))
            draw.text((x, 382), f"R-G {metrics['inside_red']:.2f} / IoU {metrics['iou']:.3f}", font=font)
            draw.text((x, 407), f"Coverage {metrics['coverage']:.1%}", font=font)
    board.save(output / "offscreen-comparison.png")
    report = {"measurement": "Mean added R-G: (lamp on - lamp off) with specular on minus the "
              "same contrast at specular off. Threshold 2 levels. One run per condition.",
              "rendering_size": [1280,720], "readback_every_other_pixel": [640,360],
              "stages_relative_to_camera_tilt_frames": measurement.RANGES,
              "sha256": {mode: digest(SHADERS[mode]) for mode in modes}, "windows": windows,
              "frame_info": {m: json.loads((samples / f"{m}_on_1.json").read_text()) for m in modes}}
    with (output / "metrics.json").open("x", encoding="utf-8") as stream:
        json.dump(report, stream, indent=2)
    print(json.dumps(windows["early"], indent=2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="New directory for this test only.")
    parser.add_argument("--modes", nargs="+", choices=SHADERS, default=list(SHADERS))
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    output = args.output.resolve()
    if output.exists() or len(set(args.modes)) != len(args.modes):
        parser.error("Choose a new output directory and specify each mode only once.")
    if len(str(output)) > 180:
        parser.error("The capture plug-in requires a shorter path.")
    manifest = inputs(args.modes)
    if args.dry_run:
        print(json.dumps(manifest, indent=2))
        return
    output.mkdir(parents=True)
    (output / "samples").mkdir()
    (output / "inputs.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    for mode in args.modes:
        for lamp in ("on", "off"):
            for specular in (True, False):
                run_case(output, mode, lamp, specular)
    if inputs(args.modes) != manifest:
        raise RuntimeError("Experiment inputs changed during the run.")
    summarize(output, args.modes)


if __name__ == "__main__":
    main()
