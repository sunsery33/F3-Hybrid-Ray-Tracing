"""Validate the five POSTAL 2 controls and quantify the final, stationary GPU readbacks."""
import argparse
import csv
import json
from pathlib import Path
import re

import numpy as np


def analyze(root):
    results={}
    depths={}
    poses=[]
    for name in ("native","host","f3-debug","f3-noaddon-debug","f3-candidate-debug"):
        folder=root/name
        sample=json.loads((folder/"metrics.json").read_bytes())
        log=(folder/"Controls.log").read_text(encoding="cp1252",errors="replace")
        if not (log.rfind("ScriptLog: NOW!") > log.rfind("going back to PlayerWalking") >
                log.rfind(": unpausing game") > log.rfind(": pausing game") >
                log.rfind("MapScreen0 P2Screen.Start()") >= 0):
            raise ValueError(f"Map not dismissed before measurement in {name}")
        if sample["exit_code"] or not sample["reached_gameplay"]:
            raise ValueError(f"Incomplete launch {name}")
        count=log.count("GL_INVALID_ENUM")
        if count!=sample["invalid_enum_total"] or (count>0)!=(name=="f3-debug"):
            raise ValueError(f"Unexpected GL errors in {name}")
        row=results[name]=dict(invalid_enum=count,exit_code=sample["exit_code"])
        if not name.endswith("-debug"):
            continue
        debug=(folder/"debug.txt").read_text()
        match=re.search(r"frames=(\d+) errors=(\d+)",debug)
        if not match or "KHR_debug available=1" not in debug:
            raise ValueError("Missing driver counters")
        row["frames"],row["driver_errors"]=map(int,match.groups())
        if bool(row["driver_errors"])!=(name=="f3-debug"):
            raise ValueError(f"Inconsistent driver errors in {name}")
        maps={}
        for label in ("GuideNow","LightNow","GlossNow"):
            buf=(folder/(label+".bin")).read_bytes()
            frame=int.from_bytes(buf[:4],"little")
            if frame!=row.setdefault("sample_frame",frame):
                raise ValueError("Readbacks span multiple frames")
            data=np.frombuffer(buf,offset=4,dtype="<f4").reshape(360,640,4)
            if not np.isfinite(data).all():
                raise ValueError("Non-finite texture")
            maps[label]=data
        with (folder/"frames.csv").open() as f:
            view=next(r for r in csv.DictReader(f) if int(r["frame"])==frame)
        poses.append([float(view[k]) for k in ("eye_x","eye_y","eye_z","forward_x","forward_y","forward_z")])
        if view["applied"]!="1" or view["screen_only"]!="0":
            raise ValueError("Wrong technique")
        depth=depths[name]=maps["GuideNow"][...,3]
        row["depth_samples"]=int(depth.size)
        row["valid"]=int((depth>1.).sum())
        row["median_axial_depth"]=float(np.median(depth))
        for key in ("LightNow","GlossNow"):
            row[key+"_rgb_mean"]=float(maps[key][...,:3].mean(dtype=np.float64))
        active=name!="f3-noaddon-debug"
        if active!=(row["valid"]>depth.size*.90) or any(
            active!=(row[key+"_rgb_mean"]>0) for key in ("LightNow","GlossNow")):
            raise ValueError(f"Unexpected lighting response in {name}")
    np.testing.assert_allclose(poses,np.tile(poses[0],(3,1)),rtol=0,atol=.001)
    a,b=depths["f3-debug"],depths["f3-candidate-debug"]
    overlap=(a>1)&(b>1)
    relative=np.abs(a[overlap]-b[overlap])/a[overlap]
    return dict(cases=results,pose=poses[0],matched_depth_samples=int(overlap.sum()),
                median_relative_depth_error=float(np.median(relative)),
                within_one_percent=float(np.mean(relative<.01)))


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("folder",type=Path)
    p.add_argument("--save",action="store_true")
    opts=p.parse_args()
    result=analyze(opts.folder)
    print(json.dumps(result,indent=2))
    if opts.save:
        with (opts.folder/"comparison.json").open("x") as stream:
            json.dump(result,stream,indent=2)
