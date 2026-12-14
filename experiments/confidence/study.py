"""Read P2 confidence in a controlled stationary, removed, restored and off-screen panel."""
import argparse
import csv
import json
import math
from pathlib import Path
import shutil
import statistics
import subprocess
import sys
import tempfile
import time

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1]
sys.path[:0]=[str(ROOT),str(ROOT/"experiments/openarena")]
from experiments.openarena import run as room
from experiments.smoke import close, viewport
import release

PROBE=HERE/"build/confidence.addon32"
ROUTE="""set bot_enable 0
set cg_draw2D 0
set cg_drawGun 0
set cg_drawCrosshair 0
set cg_bobup 0
set cg_bobpitch 0
set cg_bobroll 0
set cg_fov 110
devmap panel_on
wait 180
set fixedtime 16
set com_maxfps 125
set cl_pitchspeed 900
+lookup
wait 110
-lookup
wait 370
+lookdown
wait 180
-lookdown
wait 460
quit
"""


def variant():
    text=room.CORE.read_text(encoding="utf-8-sig")
    hook="float axial(float2 uv) {"
    if text.count(hook)!=1 or "SurfaceNow" not in text:
        raise RuntimeError("This test requires the P2 surface atlas and original axial depth entry.")
    # Test input only. Keep the actual cache update, history, camera and every
    # confidence operation intact. The grid ends much closer than 600 units
    # when the camera is looking up at the near panel.
    return text.replace(hook, "uniform float QAFree < hidden=true; >;\n"+hook+
                        "\n    if(QAFree>.5) return 600.;")


def series(path):
    with path.open(newline="") as f:
        source=list(csv.DictReader(f))
    records={int(row["frame"]):row for row in source}
    if not records or len(records)!=len(source):
        raise ValueError(f"Missing or duplicate samples in {path}.")
    return records


def analyze(folder):
    frames=series(folder/"frames.csv")
    clock=series(folder/"clock.csv")
    stats=series(folder/"confidence.csv")
    cells={i:{} for i in stats}
    with (folder/"cells.csv").open(newline="") as f:
        for row in csv.DictReader(f):
            i,s=int(row["frame"]),int(row["slot"])
            conf=float(row["confidence"])
            if s in cells[i] or not 0<=conf<=1:
                raise ValueError("Invalid confidence or duplicate slot.")
            cells[i][s]=row
    def red(i):
        return {j for j,v in cells[i].items() if int(v["red"])}
    def fresh(i):
        return {j for j in red(i) if float(cells[i][j]["ttl"])>=ttl-.0001}
    def value(i,j):
        return float(cells[i][j]["confidence"])
    def mean(i,slots):
        return statistics.mean(value(i,j) for j in slots)
    pulse=[i for i,v in stats.items() if int(v["pulse"])]
    if len(pulse)!=4 or pulse!=list(range(pulse[0],pulse[0]+4)):
        raise ValueError("Missing four-frame diagnostic depth pulse.")
    before,first,restored=pulse[0]-1,pulse[0],pulse[-1]+1
    ttl=float(stats[first]["ttl"])
    tilt=next(i for i in stats if i>restored and float(frames[i]["forward_z"])<-.998)
    leave=max(i for i in stats if restored<=i<tilt and fresh(i))
    empty=next(i for i in stats if i>=tilt and not red(i))
    end=empty+3
    for i in range(before,end+1):
        if (int(stats[i]["red"])!=len(red(i)) or int(stats[i]["refreshed"])!=len(fresh(i))
                or frames[i]["applied"]!="1" or frames[i]["screen_only"]!="0"
                or frames[i]["view"]!="0" or stats[i]["history"]!="1" or clock[i]["history"]!="1"):
            raise ValueError(f"Invalid readback, mode or temporal history at {i}.")
    # The pulse is synthetic. Score only cells which were actually refreshed
    # immediately before the pulse, not old parts outside the field of view.
    cohort=fresh(before)
    if not cohort or any(float(frames[i]["forward_z"])<=.998 for i in range(before,restored+31)):
        raise ValueError("Need the same stationary view across the removal and recovery.")
    removed={j for j in cohort if float(cells[first][j]["ttl"])==0 and value(first,j)==0}
    recovered=set.intersection(*(fresh(i) for i in range(restored,restored+31))) & removed
    if not recovered:
        raise ValueError("No continuously reobserved cells after the free-space test.")
    startup={k:mean(restored+k,recovered) for k in (0,1,4,9,19,30)}
    # Same atlas slots, after the camera has stopped. No dependence on how
    # many red cells were visible or discarded while the camera was moving.
    late=tilt+min(40,(empty-tilt)//2)
    if late<=tilt+2 or any(fresh(i) for i in range(leave+1,end+1)):
        raise ValueError("Insufficient off-screen interval or unexpected panel refresh.")
    common=set.intersection(*(red(i) for i in range(tilt,late+1)))
    if not common:
        raise ValueError("Missing tracked red surfaces during the hold.")
    seconds=sum(float(clock[i]["delta_seconds"]) for i in range(tilt+1,late+1))
    start_conf=mean(tilt,common)
    end_conf=mean(late,common)
    if start_conf<=0:
        raise ValueError("No positive confidence on the tracked surfaces.")
    duration=sum(float(clock[i]["delta_seconds"]) for i in range(leave+1,empty+1))
    prior=duration-float(clock[empty]["delta_seconds"])
    expired=all(value(empty,j)==0 and float(cells[empty][j]["ttl"])==0 for j in red(empty-1))
    checks={
        "increased_after_restoration":startup[30]>startup[0],
        "cleared_all_refreshed_slots_on_first_contradiction":len(removed)==len(cohort),
        "decreased_while_offscreen":end_conf<start_conf,
        "agrees_with_one_second_half_life_to_0_05":abs(end_conf/start_conf-2**(-seconds))<.05,
        "expired_at_ttl":prior<=ttl+.0002 and duration>=ttl-.0002,
        "confidence_reset_at_expiry":expired and all(not red(i) for i in range(empty,end+1)),
    }
    return {
        "method":"Single diagnostic panel replay. Four frames override axial depth to 600 units, then normal depth returns. Unmodified cache updates. Full textures read back. Exclude this run from performance data.",
        "removal":{"first_frame":first,"frames":4,"refreshed_red_cells":len(cohort),
                   "cleared_immediately":len(removed),"fraction":len(removed)/len(cohort)},
        "restoration":{"frame":restored,"tracked_cells":len(recovered),
                       "mean_confidence_by_relative_frame":{str(k):v for k,v in startup.items()}},
        "offscreen":{"first_held_frame":tilt,"later_frame":late,"tracked_cells":len(common),
                     "seconds":seconds,"mean_confidence_first":start_conf,"mean_confidence_later":end_conf,
                     "measured_ratio":end_conf/start_conf,"expected_ratio":2**(-seconds)},
        "expiry":{"last_refresh_frame":leave,"first_empty_frame":empty,"lifetime_seconds":ttl,
                  "seconds_last_valid":prior,"seconds_first_empty":duration},
        "checks":checks,
    }


def trial(out):
    with tempfile.TemporaryDirectory(dir=out,prefix="confidence-") as tmp:
        folder=Path(tmp)
        room.prepare(folder,"new","on",True)
        runtime=folder/"runtime"
        shutil.copyfile(PROBE,runtime/"probe.addon32")
        shader=runtime/"rt_shaders/ArenaLighting.fx"
        shader.write_text(variant(),encoding="utf8",newline="\n")
        shutil.copyfile(shader,out/shader.name)
        cfg=folder/"profile/baseoa/test.cfg"
        cfg.write_text(ROUTE,encoding="ascii")
        shutil.copyfile(cfg,out/cfg.name)
        settings=dict(fs_basepath=str(room.GAME),fs_homepath=str(folder/"profile"),**room.SETTINGS)
        cmd=[str(runtime/"openarena.exe")]
        for k,v in settings.items():
            cmd.extend(["+set",k,str(v)])
        env=release.environment()
        env.update(F3_CONFIDENCE=str(out),OA_RT_METRICS=str(out/"frames.csv"),F3_TIME_LOG=str(out/"clock.csv"))
        info=subprocess.STARTUPINFO()
        info.dwFlags|=subprocess.STARTF_USESHOWWINDOW
        info.wShowWindow=0
        proc=subprocess.Popen(cmd+["+exec","test.cfg"],cwd=runtime,env=env,startupinfo=info)
        try:
            deadline=time.monotonic()+60
            while proc.poll() is None and time.monotonic()<deadline:
                viewport(proc.pid)
                time.sleep(.08)
            if proc.poll() is None:
                raise TimeoutError("Confidence test timeout")
        finally:
            close(proc)
            for name in ("runtime/ReShade.log","profile/baseoa/qconsole.log","runtime/active.ini"):
                if (folder/name).is_file():
                    shutil.copyfile(folder/name,out/Path(name).name)
        if proc.returncode or "Failed to compile" in (out/"ReShade.log").read_text(errors="replace"):
            raise RuntimeError("OpenArena or the diagnostic shader failed.")


def main():
    p=argparse.ArgumentParser(description=__doc__)
    mode=p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--output",type=Path)
    mode.add_argument("--verify",type=Path)
    mode.add_argument("--dry-run",action="store_true")
    args=p.parse_args()
    if args.verify:
        report=analyze(args.verify)
        if report!=json.loads((args.verify/"summary.json").read_text(encoding="utf8")):
            raise ValueError("Stored summary differs from raw samples.")
    else:
        import hashlib
        manifest=room.inputs(["new"])
        manifest["route"]=ROUTE
        manifest.pop("capture_step_frames",None)
        manifest.pop("window_frames",None)
        for f in (Path(__file__),HERE/"build.cmd",HERE/"confidence.cpp",PROBE):
            manifest["sha256"][f.relative_to(room.WORKSPACE).as_posix()]=release.digest(f)
        manifest["diagnostic_shader_sha256"]=hashlib.sha256(variant().encode("utf8")).hexdigest()
        if args.dry_run:
            print(json.dumps(manifest,indent=2))
            return
        out=args.output.resolve()
        if len(str(out))>175:
            raise ValueError("Please choose a shorter results path.")
        out.mkdir(parents=True)
        (out/"inputs.json").write_text(json.dumps(manifest,indent=2),encoding="utf8")
        trial(out)
        report=analyze(out)
        (out/"summary.json").write_text(json.dumps(report,indent=2),encoding="utf8")
    print(json.dumps(report,indent=2))
    if not all(report["checks"].values()):
        raise RuntimeError("One or more confidence checks failed. See summary.json.")


if __name__=="__main__":
    main()
