"""Replay OpenArena with opt-in GPU timestamps at four technique boundaries."""
import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from experiments.performance import run as perf
from experiments.smoke import close,wait_ready
import release


def profile(dest, args, mode):
    dest.mkdir()
    with tempfile.TemporaryDirectory(dir=dest) as tmp:
        folder=Path(tmp)
        cmd,env=perf.setup(folder,dest,args,mode)
        shader=folder/"rt_shaders/ArenaLighting.fx"
        shader.write_text("#define F3_PROFILE 1\n"+shader.read_text(encoding="utf-8-sig"),
                          encoding="utf8",newline="\n")
        names=",".join(name+"@ArenaLighting.fx" for name in ("F3Prepare","F3Grid","F3Trace","ArenaLighting"))
        preset=folder/"02-Hybrid.ini"
        preset.write_text(f"Techniques={names}\nTechniqueSorting={names}\n",encoding="ascii")
        data=json.loads((dest/"inputs.json").read_text())
        data["defines"]["F3_PROFILE"]=1
        for f in (preset,shader):
            data["sha256"][f.name]=release.digest(f)
        perf.write(dest/"inputs.json",data)
        proc=subprocess.Popen(cmd,cwd=folder,env=env)
        try:
            wait_ready(proc,dest/"observed.csv")
            proc.wait(timeout=55)
        finally:
            close(proc)
            for path in ("ReShade.log","profile/baseoa/qconsole.log"):
                if (folder/path).exists():
                    shutil.copyfile(folder/path,dest/Path(path).name)
    if proc.returncode or "Failed to compile" in (dest/"ReShade.log").read_text(errors="replace"):
        raise RuntimeError("Profiling pass failed")
    result=perf.measure(dest,args.game,mode,True)
    rows=[r for r in perf.load_rows(dest/"gpu.csv")
          if result["first_frame"]<=int(r["frame"])<=result["last_frame"]]
    for key in ("prepare_ms","grid_ms","trace_ms","resolve_ms"):
        intervals=[float(r[key]) for r in rows]
        if min(intervals)<0 or max(intervals)==0:
            raise ValueError("Missing timestamp "+key)
        result[key]=perf.stats(intervals)
    perf.write(dest/"metrics.json",result)
    print(mode,{k:result[k]["median_ms"] for k in result if k.endswith("_ms")},flush=True)
    return result


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output",type=Path,required=True)
    args=parser.parse_args()
    args.game="openarena"
    args.map="oa_dm1"
    args.uncapped_oa=False
    output=args.output.resolve()
    output.mkdir(parents=True)
    results={mode:profile(output/mode,args,mode) for mode in ("f3","f7")}
    results["note"]="Separate instrumented techniques. Prepare includes source/depth/light tiles. Trace includes temporal reuse. Resolve includes history copy, spatial filter and composition."
    perf.write(output/"summary.json",results)
