"""OpenArena panel replay with same-frame full and zero-specular composition."""
import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from unittest.mock import patch

if __name__=="__main__" and not all(importlib.util.find_spec(x) for x in ("numpy","PIL")):
    python=Path(__file__).resolve().parents[3]/"dlss5_stereo_pilot/.venv/Scripts/python.exe"
    if python.is_file() and python.resolve()!=Path(sys.executable).resolve():
        raise SystemExit(subprocess.call([str(python),"-B",str(Path(__file__).resolve()),*sys.argv[1:]]))
from compare import MODES, P1_HASH, digest, panel, np, Image, read
import run as room

PROBE=Path(__file__).resolve().parents[1]/"ablation/build/paired.addon32"


def instrument(mode):
    source=room.SHADERS[mode].read_text(encoding="utf-8-sig")
    # All passes through temporal and spatial filtering are shared. The second
    # output lane only removes the final specular term at the same sample UV.
    changes=[
        ("float4 original=tex2Dlod(ColorS,float4(uv,0,0));",
         """float pairIndex=floor(sv.x*.5);
    bool baseline=floor(sv.x)>2.*pairIndex;
    uv.x=(2.*pairIndex+.5)*Pixel.x;
    float4 original=tex2Dlod(ColorS,float4(uv,0,0));"""),
        ("float3 specular=ReflectionAmount*gloss.rgb;",
         "float3 specular=ReflectionAmount*gloss.rgb;\n    if(baseline) specular=0.;")]
    for old,new in changes:
        if source.count(old)!=1:
            raise RuntimeError(f"Unrecognized composite code in {mode}: {old}")
        source=source.replace(old,new)
    return source.encode("utf8")


def manifest(modes):
    data=room.inputs(modes)
    if digest(room.P1)!=P1_HASH:
        raise ValueError("P1 snapshot differs from the verified release.")
    files=[PROBE,Path(__file__).resolve(),Path(__file__).resolve().with_name("compare.py")]
    data["sha256"].update({p.relative_to(room.WORKSPACE).as_posix():digest(p) for p in files})
    data["capture_step_frames"]=1
    data["official_sha256"]={m:digest(room.SHADERS[m]) for m in modes}
    data["diagnostic_sha256"]={m:hashlib.sha256(instrument(m)).hexdigest() for m in modes}
    data["capture"]="One run per lamp state. Adjacent output pixels emit the same UV with or without specular. Shared trace, history, GI and AO. Raw input sampled at the even pixel. The effect uniform stays at 0.65 for both lanes."
    return data


def analyze(folder,mode,lamp,output):
    source_pixels=panel.pixels
    def read_lane(path,row,stage):
        if stage=="raw":
            return source_pixels(path,row,stage)
        index=int(row[0])
        with Image.open(path/f"{index:05d}-lit.ppm") as im:
            pair=np.array(im,dtype=np.int16)
        if pair.shape!=(360,1280,3):
            raise ValueError(f"Expected a paired framebuffer at {index}.")
        if np.min(pair[48:,::2]-pair[48:,1::2]) < -1:
            raise ValueError(f"Negative matched specular contribution on the measured floor at {index}.")
        return pair[:,lane::2]

    refs=[]
    for lane in (0,1):
        branch=folder/f"lane{lane}"
        branch.mkdir()
        # Reuse the official analyzer, including geometry, pose, clock and
        # measured technique checks. Both lanes use the real gain-on preset.
        with patch.object(panel,"pixels",read_lane):
            panel.analyze(folder,mode,lamp,True,branch)
        src=f"{mode}_{lamp}_1"
        dest=f"{mode}_{lamp}_{1-lane}"
        record=read(branch/(src+".json"))
        refs.append(record)
        output_record={"paired_lane":lane,**record}
        (output/(dest+".json")).write_text(json.dumps(output_record,indent=2))
        shutil.copyfile(branch/(src+".npz"),output/(dest+".npz"))
        for path in branch.glob("*.png"):
            if lane==0:
                shutil.copyfile(path,output/path.name)
            elif path.name.endswith("-lit.png"):
                shutil.copyfile(path,output/path.name.replace("-lit.png","-matte.png"))
    if refs[0]!=refs[1]:
        raise ValueError("Paired lanes selected different frames.")


def capture(output,mode,lamp,expected):
    key=f"{mode}_{lamp}"
    print("Capturing",key,flush=True)
    log=output/key
    log.mkdir()
    with tempfile.TemporaryDirectory(dir=output,prefix="pair-") as tmp:
        folder=Path(tmp)
        room.prepare(folder,mode,lamp,True)
        runtime=folder/"runtime"
        shader=runtime/"rt_shaders/ArenaLighting.fx"
        if digest(shader)!=expected["official_sha256"][mode]:
            raise ValueError("Staged production shader differs.")
        shader.write_bytes(instrument(mode))
        if digest(shader)!=expected["diagnostic_sha256"][mode]:
            raise ValueError("Diagnostic shader differs.")
        shutil.copyfile(PROBE,runtime/"probe.addon32")
        try:
            room.launch(folder,mode)
            analyze(folder,mode,lamp,output/"samples")
        finally:
            for item in ("frames.csv","states.csv","poses.csv","clock.csv","profile/baseoa/test.cfg",
                         "runtime/active.ini","runtime/rt_shaders/ArenaLighting.fx","runtime/ReShade.log"):
                if (folder/item).is_file():
                    shutil.copyfile(folder/item,log/Path(item).name)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output",type=Path,required=True)
    parser.add_argument("--modes",nargs="+",choices=MODES,default=list(MODES))
    parser.add_argument("--dry-run",action="store_true")
    args=parser.parse_args()
    out=args.output.resolve()
    if out.exists() or len(str(out))>166 or len(set(args.modes))!=len(args.modes):
        parser.error("Choose a short new output path and unique modes.")
    inputs=manifest(args.modes)
    if args.dry_run:
        print(json.dumps(inputs,indent=2))
        return
    out.mkdir(parents=True)
    (out/"inputs.json").write_text(json.dumps(inputs,indent=2))
    (out/"samples").mkdir()
    for mode in args.modes:
        for lamp in ("on","off"):
            capture(out,mode,lamp,inputs)
    if inputs!=manifest(args.modes):
        raise ValueError("The inputs changed during replay.")
    room.summarize(out,args.modes)
    m=read(out/"metrics.json")
    m["measurement"]=inputs["capture"]+" Difference in lamp-on vs lamp-off specular R-G, threshold 2."
    m["diagnostic_sha256"]=inputs["diagnostic_sha256"]
    (out/"metrics.json").write_text(json.dumps(m,indent=2))


if __name__=="__main__":
    main()
