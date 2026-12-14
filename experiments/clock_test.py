"""Read the live red voxel population while turning away from a known panel."""
import argparse
import csv
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT), str(ROOT/"experiments/openarena")]
import release
from experiments.smoke import close, viewport
from experiments.openarena import run as panel


def rows(path):
    with path.open() as stream:
        return {int(r["frame"]):r for r in csv.DictReader(stream)}


def analyze(folder, cap):
    frames=rows(folder/"frames.csv")
    grid=rows(folder/"grid.csv")
    times=rows(folder/"clock.csv")
    # The lower edge is 51 degrees above horizontal. At a downward pitch
    # of 5.7 degrees the entire panel lies beyond the 39 degree vertical half-FOV.
    # At 30 FPS the cache can expire during the turn, well before looking straight down.
    tilt=next(i for i,r in frames.items() if float(r["forward_z"])<-.1)
    stop=next((i for i,r in frames.items() if i>tilt and float(r["forward_z"])>0),max(frames))
    ttl=float(times[tilt]["lifetime_seconds"])
    last=max(i for i,r in grid.items() if i<tilt and abs(float(r["max_remaining"])-ttl)<1e-5)
    first_empty=next(i for i in range(tilt,stop) if int(grid[i]["red_cells"])==0)
    if first_empty<=tilt or first_empty>=stop-2:
        raise ValueError("Need a nonempty grid after tilting and an observed transition to zero.")
    elapsed=0.
    max_error=0.
    for i in range(last+1,first_empty+1):
        if times[i]["history"]!="1" or frames[i]["applied"]!="1":
            raise ValueError("History reset during clock test.")
        elapsed+=float(times[i]["delta_seconds"])
        max_error=max(max_error,abs(float(grid[i]["max_remaining"])-max(0.,ttl-elapsed)))
    if max_error>.0002 or any(int(grid[i]["red_cells"]) for i in range(first_empty,stop)):
        raise ValueError("GPU red cell countdown deviated from elapsed time or reappeared.")
    before=float(grid[first_empty-1]["time"])-float(grid[last]["time"])
    after=float(grid[first_empty]["time"])-float(grid[last]["time"])
    if before>ttl+.01 or after<ttl-.01 or after>ttl+2./cap+.02:
        raise ValueError("Observer wall clock disagrees with expiry.")
    return dict(cap=cap,lifetime_seconds=ttl,last_refresh_frame=last,tilt_frame=tilt,
                last_refresh_cells=int(grid[last]["red_cells"]),cells_at_tilt=int(grid[tilt]["red_cells"]),
                first_empty_frame=first_empty,frames_to_expiry=first_empty-last,
                observed_fps=(first_empty-last)/after,seconds_last_nonempty=before,
                seconds_first_empty=after,elapsed_seconds=elapsed,max_countdown_error_seconds=max_error)


def trial(output,cap):
    target=output/str(cap)
    target.mkdir()
    with tempfile.TemporaryDirectory(dir=target) as tmp:
        folder=Path(tmp)
        panel.prepare(folder,"new","on",True)
        runtime=folder/"runtime"
        shutil.copyfile(release.BUILD/"tests/gpu.addon32",runtime/"gpu.addon32")
        cfg=folder/"profile/baseoa/test.cfg"
        # Startup is unrestricted. Apply the cap while the lamp is still visible.
        route=panel.ROUTE.format(lamp="on").split("wait 200")[0]
        route+=f"wait 50\nset com_maxfps {cap}\nwait 30\nset cl_pitchspeed 9000\n+lookdown\nwait 100\n-lookdown\nwait {4*cap}\nquit\n"
        cfg.write_text(route,encoding="ascii")
        shutil.copyfile(cfg,target/"test.cfg")
        settings=dict(fs_basepath=str(panel.GAME),fs_homepath=str(folder/"profile"),**panel.SETTINGS)
        cmd=[str(runtime/"openarena.exe")]
        for k,v in settings.items():
            cmd.extend(["+set",k,str(v)])
        env=release.environment()
        env.update(OA_RT_METRICS=str(target/"frames.csv"),F3_GRID_LOG=str(target/"grid.csv"),
                   F3_TIME_LOG=str(target/"clock.csv"))
        proc=subprocess.Popen(cmd+["+exec","test.cfg"],env=env,cwd=runtime)
        try:
            deadline=time.monotonic()+50
            while proc.poll() is None and time.monotonic()<deadline:
                viewport(proc.pid)
                time.sleep(.08)
            if proc.poll() is None:
                raise TimeoutError(cap)
        finally:
            close(proc)
            for f in ("runtime/ReShade.log","profile/baseoa/qconsole.log"):
                if (folder/f).is_file():
                    shutil.copyfile(folder/f,target/Path(f).name)
        if proc.returncode or "Failed to compile" in (target/"ReShade.log").read_text(errors="replace"):
            raise RuntimeError(f"Game error at {cap} FPS")
    result=analyze(target,cap)
    (target/"metrics.json").write_text(json.dumps(result,indent=2))
    print(result,flush=True)
    return result


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--output",type=Path,required=True)
    p.add_argument("--caps",type=int,nargs="+",choices=[30,60,125,200,300],default=[30,60,125,200])
    args=p.parse_args()
    dest=args.output.resolve()
    dest.mkdir(parents=True)
    manifest=panel.inputs(["new"])
    manifest["sha256"]["gpu.addon32"]=release.digest(release.BUILD/"tests/gpu.addon32")
    manifest["sha256"]["clock_test.py"]=release.digest(Path(__file__))
    manifest.pop("route")
    (dest/"inputs.json").write_text(json.dumps(manifest,indent=2))
    runs=[trial(dest,cap) for cap in args.caps]
    (dest/"summary.json").write_text(json.dumps(runs,indent=2))
