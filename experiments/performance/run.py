"""Measure the same six-second presentation and GPU intervals on two offline engines."""
import argparse
import csv
import json
import math
from pathlib import Path
import re
import shutil
from statistics import median
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
import release
from experiments.smoke import close, config, stage, wait_ready


MODES = {
    "f2": {}, "f3": {}, "f7": {},
    "nocache": {"F3_WORLD_CACHE": 0},
    "a": {"F3_TEMPORAL": 0, "F3_SPATIAL": 0, "F3_ADAPTIVE": 0},
    "b": {"F3_TEMPORAL": 1, "F3_SPATIAL": 0, "F3_ADAPTIVE": 0},
    "c": {"F3_TEMPORAL": 1, "F3_SPATIAL": 1, "F3_ADAPTIVE": 0},
}
WARMUP_MS, SAMPLE_MS, TAIL_MS = 2000, 6000, 500
GPU = release.BUILD / "tests/gpu.addon32"


def write(path, data):
    path.write_text(json.dumps(data, indent=2, allow_nan=False), encoding="utf8")


def load_rows(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    if len({r["frame"] for r in rows}) != len(rows):
        raise ValueError(f"Duplicate frame ID in {path}")
    return rows


def time_window(rows, game):
    """Select by elapsed time, keeping stalls. Validate the entire window, never cherry-pick frames."""
    if not rows:
        raise ValueError("Empty frame log.")
    dt = [float(r["ms"]) for r in rows]
    if any(not math.isfinite(x) or x <= 0 for x in dt):
        raise ValueError("Invalid frame interval.")
    if any(int(b["frame"]) != int(a["frame"]) + 1 for a,b in zip(rows,rows[1:])):
        raise ValueError("Gap in frame log.")
    if game == "openarena":
        first = next(i for i,r in enumerate(rows) if int(r["world_draws"]) > 0)
        start = sum(dt[:first+1]) + WARMUP_MS
    else:
        # The process is kept alive for warmup, the sample window, and an extra
        # tail after the engine explicitly reports it has returned to gameplay.
        start = sum(dt) - SAMPLE_MS - TAIL_MS
    if start < WARMUP_MS or sum(dt) < start + SAMPLE_MS:
        raise ValueError("Replay too short.")
    elapsed = 0.
    selected = []
    for r, interval in zip(rows,dt):
        elapsed += interval
        if start < elapsed <= start + SAMPLE_MS:
            selected.append(r)
    if len(selected) < 60 or any(int(r["world_draws"]) < 1 for r in selected):
        raise ValueError("Missing world camera in timing window.")
    return selected


def stats(ms):
    ordered = sorted(ms)
    n = len(ordered)
    return {"samples":n, "mean_ms":sum(ms)/n, "median_ms":median(ordered),
            "p95_ms":ordered[math.ceil(.95*n)-1]}


def measure(folder, game, mode, gpu):
    frames = time_window(load_rows(folder/"frames.csv"),game)
    observed = {r["frame"]: r for r in load_rows(folder/"observed.csv")}
    for frame in frames:
        n = frame["frame"]
        o = observed[n]
        if (int(o["seq"]) != int(n)%4096 or o["enabled"] != "1" or o["valid"] != "1"
                or int(frame["applied"]) != (mode != "f2") or o["f3"] != frame["applied"]
                or o["dh"] != "0" or o["view"] != "0" or frame["view"] != "0"
                or o["screen_only"] != frame["screen_only"] or int(frame["screen_only"]) != (mode=="f7")):
            raise ValueError(f"Wrong mode or observer state in {folder.name} at frame {n}.")
    ms = [float(r["ms"]) for r in frames]
    present = stats(ms)
    present.update(fps=1000/present["mean_ms"], duration_ms=sum(ms),
                   p95_meets_33_3ms=present["p95_ms"] <= 33.3)
    result = {"game":game, "mode":mode, "first_frame":int(frames[0]["frame"]),
              "last_frame":int(frames[-1]["frame"]), "present":present, "gpu":None}
    keys = ("eye_x","eye_y","eye_z","forward_x","forward_y","forward_z")
    result["poses"] = [[float(row[k]) for k in keys] for row in (frames[0],frames[len(frames)//2],frames[-1])]
    result["median_world_draws"] = median(int(r["world_draws"]) for r in frames)
    if gpu:
        selected = {r["frame"] for r in frames}
        values = [float(r["gpu_ms"]) for r in load_rows(folder/"gpu.csv")
                  if r["frame"] in selected and float(r["gpu_ms"]) >= 0]
        if values:
            result["gpu"] = stats(values)
            result["gpu"]["coverage"] = len(values)/len(frames)
        if mode != "f2" and (len(values) < .90*len(frames) or not any(values)):
            raise ValueError(f"Insufficient GPU timing coverage in {folder.name}: {len(values)}/{len(frames)}")
    return result


def postal_gameplay(proc, folder, output):
    # No live log polling. After the GL fix UE2 buffers the last log block
    # until shutdown. Advance both map prompts in the owned game viewport.
    from experiments.postal_input import Driver
    driver=Driver(proc)
    try:
        driver.enter()
        try:
            proc.wait(timeout=(WARMUP_MS+SAMPLE_MS+TAIL_MS)/1000+.25)
        except subprocess.TimeoutExpired:
            driver.verify()
            return
        raise RuntimeError("POSTAL 2 exited in the sampling window.")
    finally:
        close(proc)
        driver.restore()


def confirm_postal_gameplay(folder):
    log=(folder/"Controls.log").read_text(encoding="cp1252",errors="replace")
    if not (log.rfind("NOW!")>log.rfind("going back to PlayerWalking")>
            log.rfind(": unpausing game")>log.rfind(": pausing game")>=0):
        raise RuntimeError("No confirmed gameplay before the timed interval.")


def setup(folder, output, args, mode):
    game = args.game
    oa = game=="openarena"
    preset = ("01-Original.ini" if mode=="f2" else "02-Hybrid.ini") if oa else (
        "original.ini" if mode=="f2" else "hybrid.ini")
    cmd = stage(game,folder,output,preset,args.map,timing=True)
    if oa:
        cmd[cmd.index("com_maxfps")+1] = "0" if args.uncapped_oa else "200"
    else:
        config(output/"ReShade.ini",folder/"ReShade.ini",
               {key:".\\"+preset for key in ("PresetPath","StartupPresetPath")})
        shutil.copyfile(folder/"ReShade.ini",output/"ReShade.ini")
        cmd.append("-forcelogflush")
    shader = folder/("rt_shaders" if oa else "effects")/"ArenaLighting.fx"
    defines = "".join(f"#define {k} {v}\n" for k,v in MODES[mode].items())
    if defines:
        source = shader.read_text(encoding="utf-8-sig")
        for key in MODES[mode]:
            if key not in source:
                raise ValueError(f"Missing shader switch {key}.")
        shader.write_text(defines+source,encoding="utf8",newline="\n")
    shutil.copyfile(release.BUILD/"tests/observe.addon32",folder/"observe.addon32")
    env = release.environment()
    env.update(OA_RT_METRICS=str(output/"frames.csv"), F3_OBSERVE=str(output/"observed.csv"))
    if mode=="f7":
        env["F3_SCREEN"] = "1"
    if GPU.is_file():
        shutil.copyfile(GPU,folder/GPU.name)
        env["F3_GPU_LOG"] = str(output/"gpu.csv")
    files = [shader,folder/preset,folder/"ReShade.ini",Path(cmd[0]),folder/"opengl32.dll",
             *folder.glob("*.addon32")]
    files.extend([release.OA/"results"/f"ab_{args.map}.dm_71"] if oa else
                 [folder/"F3Game.ini",folder/"F3User.ini",release.POSTAL/"unpacked/Maps/suburbs-demo.fuk"])
    write(output/"inputs.json", dict(defines=MODES[mode],mode=mode,command=cmd,
          sha256={p.name:release.digest(p) for p in files},screen_only=mode=="f7"))
    return cmd, env


def trial(output,args,mode):
    output.mkdir()
    oa = args.game=="openarena"
    parent = output if oa else release.POSTAL/"unpacked"
    with tempfile.TemporaryDirectory(dir=parent,prefix="f3-perf-") as name:
        folder = Path(name)
        cmd,env = setup(folder,output,args,mode)
        info = subprocess.STARTUPINFO()
        info.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        info.wShowWindow = 0
        proc = subprocess.Popen(cmd,cwd=folder,env=env,startupinfo=info if oa else None)
        try:
            if oa:
                wait_ready(proc,output/"observed.csv")
                proc.wait(timeout=55)
            else:
                postal_gameplay(proc,folder,output)
        finally:
            close(proc)
            for log in ("ReShade.log","Controls.log","profile/baseoa/qconsole.log","stderr.txt"):
                if (folder/log).is_file():
                    shutil.copyfile(folder/log,output/Path(log).name)
    log = (output/"ReShade.log").read_text(errors="replace")
    if proc.returncode or "Failed to compile" in log or "1280x720" not in log:
        raise RuntimeError(f"Invalid rendering run in {output}. Exit {proc.returncode}")
    if not oa:
        confirm_postal_gameplay(output)
    result = measure(output,args.game,mode,GPU.is_file())
    hardware = re.findall(r"Running on (.+)",log)
    result["renderer"] = hardware[-1] if hardware else None
    write(output/"metrics.json",result)
    return result


def summarize(results):
    by_mode = {}
    for row in results:
        by_mode.setdefault(row["mode"], []).append(row)
    aggregate = {}
    for mode, runs in by_mode.items():
        aggregate[mode] = {"runs":len(runs)}
        for source in ("present","gpu"):
            values = [r[source] for r in runs if r[source]]
            if not values:
                continue
            entry = {k:median(r[k] for r in values) for k in ("mean_ms","median_ms","p95_ms")}
            entry["samples"] = sum(r["samples"] for r in values)
            if source=="present":
                entry["fps"] = median(r["fps"] for r in values)
            aggregate[mode][source] = entry
    pairs = {}
    for high,low in (("f3","f2"),("f3","f7"),("f7","nocache"),("f3","nocache"),
                     ("b","a"),("c","b"),("f3","c")):
        if high not in by_mode or low not in by_mode:
            continue
        row = {}
        for source in ("present","gpu"):
            differences = [x[source]["median_ms"]-y[source]["median_ms"]
                           for x,y in zip(by_mode[high],by_mode[low]) if x[source] and y[source]]
            if differences:
                row[source+"_median_ms_delta"] = median(differences)
        pairs[high+"-minus-"+low] = row
    return {"median_of_runs":aggregate, "paired_by_repetition":pairs, "runs":results}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--game",choices=("openarena","postal2"),required=True)
    parser.add_argument("--output",type=Path,required=True)
    parser.add_argument("--modes",nargs="+",choices=MODES)
    parser.add_argument("--repeat",type=int,default=1)
    parser.add_argument("--uncapped-oa",action="store_true")
    parser.add_argument("--map",choices=("oa_dm1","oa_rpg3dm2"),default="oa_dm1")
    parser.add_argument("--dry-run",action="store_true")
    args = parser.parse_args()
    oa = args.game=="openarena"
    modes = args.modes or (list(MODES) if oa else ["f2","f3","f7"])
    output = args.output.resolve()
    if args.repeat<1 or len(modes)!=len(set(modes)) or output.exists() or len(str(output))>180:
        parser.error("Specify unique modes, positive repetitions and a new short output directory.")
    if not oa and args.uncapped_oa:
        parser.error("--uncapped-oa is OpenArena specific.")
    protocol = dict(game=args.game,scene=args.map if oa else "suburbs-demo.fuk, opening yard after PlayerWalking",
                    resolution=[1280,720],warmup_ms=WARMUP_MS,sample_ms=SAMPLE_MS,
                    frame_limit=("unlimited" if args.uncapped_oa else "200") if oa else "native (~200)",
                    modes=modes,repetitions=args.repeat,gpu_plugin=GPU.is_file(),
                    source_sha256=release.digest(release.CORE),script_sha256=release.digest(Path(__file__)),
                    definition="Present interval with observer, no screenshot readbacks. P95 nearest rank. "
                    "GPU interval is the ReShade effects span. F2 retains the host. F7 still updates voxels. "
                    "Only nocache compiles out voxel work. F3 is variant D. Differences are between "
                    "separate runs, not per-pass timestamps. Frame caps can mask GPU cost.")
    print(json.dumps(protocol,indent=2),flush=True)
    if args.dry_run:
        return
    output.mkdir(parents=True)
    write(output/"protocol.json",protocol)
    runs = []
    for rep in range(1,args.repeat+1):
        for mode in modes if rep%2 else reversed(modes):
            tag = f"{rep:02d}-{mode}"
            print("Starting",tag,flush=True)
            result = trial(output/tag,args,mode)
            result["repetition"] = rep
            runs.append(result)
            print(tag,result["present"],result["gpu"],flush=True)
    write(output/"summary.json",summarize(runs))
    print("Finished",output,flush=True)


if __name__=="__main__":
    main()
