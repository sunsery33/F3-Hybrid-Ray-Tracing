"""Read-only recomputation of all A–D quality scores from the compact evidence."""
import csv
import hashlib
import json
from pathlib import Path
import sys

import numpy as np
from PIL import Image

import study


def verify(folder):
    report=json.loads((folder/"metrics.json").read_text(encoding="utf8"))
    inputs=json.loads((folder/"inputs.json").read_text(encoding="utf8"))
    reference=None
    for key in study.FLAGS:
        run=folder/key
        text=(run/"ArenaLighting.fx").read_text(encoding="utf8")
        if hashlib.sha256(text.encode()).hexdigest()!=inputs["shader_text_sha256"][key]:
            raise ValueError(f"{key} diagnostic shader differs from the recorded source.")
        with (run/"history.csv").open() as f:
            timeline=list(csv.DictReader(f))
        trajectory=np.array([float(r["forward_z"]) for r in timeline])
        if reference is None:
            reference=trajectory
        np.testing.assert_allclose(trajectory,reference,rtol=0,atol=.001)
        with np.load(run/"evidence.npz",allow_pickle=False) as data:
            floor=data["static_floor_rgb"]
            delta=data["mirror_red_delta"]
            profiles=data["edge_profiles"]
        if len(timeline)!=study.PRE+study.POST or len(timeline)!=len(delta) or len(floor)!=study.PRE:
            raise ValueError("Truncated evidence.")
        signal=[]
        for i,r in enumerate(timeline):
            t=int(r["relative_frame"])
            if t!=i-study.PRE:
                raise ValueError("Missing or duplicated frames.")
            x0,x1,y0,y1=(int(r[k]) for k in ("x0","x1","y0","y1"))
            signal.append(delta[i,y0-70:y1-70,x0-250:x1-250].mean())
            if t<0:
                np.testing.assert_allclose(delta[i,y0-70:y1-70].mean(axis=0),profiles[i,250:390])
            if t in (-1,0,5,10,20,40,study.POST-1):
                tag="static" if t==-1 else f"cut{t:02d}"
                with Image.open(run/f"{tag}-lit.png") as lit, Image.open(run/f"{tag}-control.png") as ref:
                    red_delta=np.asarray(lit,dtype="i2")[...,0]-np.asarray(ref,dtype="i2")[...,0]
                np.testing.assert_array_equal(red_delta[70:,250:390],delta[i])
        np.testing.assert_allclose(signal,[float(r["red_lit_minus_control"]) for r in timeline])
        tail=np.asarray(signal[study.PRE:])
        duration=max([i+1 for i,n in enumerate(tail) if n>=study.THRESHOLD],default=0)
        recomputed=dict(static_rgb_sigma=floor.std(axis=0,ddof=1).mean(),
                        edge_10_90_width_px=study.edge_width(profiles.mean(axis=0)),
                        warm_specular_red=np.mean(signal[:study.PRE]),first_cut_red=tail[0],
                        residual_frames=duration,red_level_frames=tail.sum())
        for field,value in recomputed.items():
            np.testing.assert_allclose(value,report["results"][key][field],rtol=1.e-7)
        print(f"{key} matched {len(timeline)} paired samples and {len(recomputed)} measurements.")


if __name__=="__main__":
    verify(Path(sys.argv[1]))
