"""Measure material attenuation in three real game views using paired effects in a single frame."""
import argparse
import csv
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

import numpy as np
from PIL import Image, ImageDraw, ImageFont

HERE = Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parents[1]))
import release
from experiments.smoke import stage, wait_ready, close
from experiments.performance.run import postal_gameplay, confirm_postal_gameplay

CAPTURE = release.OA/"test/capture.addon32"
# Rectangles chosen on the unmodified game (F2) before running the material shader.
# Coordinates are on a 640 x 360 sample grid. Labels describe appearance only.
CASES = {
    "metal": ("oa_rpg3dm2", (157,282,269,307), (1088.,128.,242.125,-.7071,.7071,0.)),
    "stone": ("oa_dm1", (228,278,303,319), (-392.669,768.,50.125,1.,0.,0.)),
    "soil": ("postal2", (41,305,482,351), (3536.548,-12296.325,-4293.957,.9998,.0192,0.)),
}


def write_json(path, payload):
    path.write_text(json.dumps(payload, indent=2, allow_nan=False),encoding="utf8")


def instrument(text):
    """A and B share geometry, screen, voxel data, frame seed and diffuse. Keep separate gloss histories."""
    def change(old,new):
        nonlocal text
        if text.count(old)!=1:
            raise RuntimeError(f"Unexpected shader near {old}")
        text=text.replace(old,new)

    change("TEX(GuideNow,", """TEX(PlainNow,HALF_W,HALF_H) TEX(PlainOld,HALF_W,HALF_H)
TEX(MaterialData,HALF_W,HALF_H)
NEAREST(PlainS,PlainNow) NEAREST(PlainOldS,PlainOld) NEAREST(MaterialS,MaterialData)
TEX(GuideNow,""")
    change("float4 guide:SV_Target2;","float4 guide:SV_Target2; float4 plain:SV_Target3; float4 terms:SV_Target4;")
    change("LightingOut Trace(float4 sv:SV_Position,float2 uv:TEXCOORD0) {",
           "LightingOut pairedTrace(float4 sv,float2 uv,bool neutral) {")
    change("o.guide=0;","o.guide=0; o.plain=0; o.terms=0;")
    change("float2 material=materialResponse(uv,z,n);",
           """float2 material=neutral?float2(1.,0.):materialResponse(uv,z,n);
        o.terms=float4(material,floorWeight,1.);""")
    change("float4 gloss=tex2Dlod(OldGlossS,float4(q.xy,0,0));",
           "float4 gloss=neutral?tex2Dlod(PlainOldS,float4(q.xy,0,0)):tex2Dlod(OldGlossS,float4(q.xy,0,0));")
    change("LightingOut SaveLighting(", """LightingOut Trace(float4 sv:SV_Position,float2 uv:TEXCOORD0) {
    LightingOut a=pairedTrace(sv,uv,false);
    LightingOut b=pairedTrace(sv,uv,true);
    a.plain=b.gloss;
    return a;
}
LightingOut SaveLighting(""")
    change("o.guide=tex2Dlod(GuideS,","o.plain=tex2Dlod(PlainS,float4(uv,0,0));o.terms=0.;o.guide=tex2Dlod(GuideS,")
    change("RenderTarget2=GuideNow;", "RenderTarget2=GuideNow; RenderTarget3=PlainNow; RenderTarget4=MaterialData;")
    change("RenderTarget2=GuideOld;", "RenderTarget2=GuideOld; RenderTarget3=PlainOld;")
    # Each 2x2 block reports the same UV in all four lanes. Coordinates are
    # based on the game UV, independent of the OpenGL convention for SV_Position.
    old="    float4 original=tex2Dlod(ColorS,float4(uv,0,0));"
    change(old,"""    float2 block=floor(uv*float2(BUFFER_WIDTH,BUFFER_HEIGHT)*.5);
    float2 part=floor(uv*float2(BUFFER_WIDTH,BUFFER_HEIGHT))-2.*block;
    float lane=part.x+2.*part.y;
    uv=(2.*block+.5)*Pixel;
"""+old)
    text=text.replace("return original;","return lane>2.5?float4(0.,0.,0.,1.):original;")
    change("    float4 light=0.,gloss=0.; float weights=0.;",
           """    if(lane>2.5) return tex2Dlod(MaterialS,float4(uv,0,0));
    float4 light=0.,gloss=0.; float weights=0.;""")
    change("gloss+=w*tex2Dlod(GlossS,float4(at,0,0));",
           "gloss+=w*(lane<.5?tex2Dlod(PlainS,float4(at,0,0)):tex2Dlod(GlossS,float4(at,0,0)));")
    change("float3 specular=ReflectionAmount*gloss.rgb;",
           "float3 specular=ReflectionAmount*gloss.rgb; if(lane>1.5) specular=0.;")
    return text


def selected(folder,key):
    with (folder/"frames.csv").open() as stream:
        frames={int(r["frame"]):r for r in csv.DictReader(stream)}
    with (folder/"states.csv").open() as stream:
        states={int(r[0]):r for r in csv.reader(stream)}
    wall=np.cumsum([float(frames[i]["ms"]) for i in range(max(frames)+1)])
    if key=="soil":
        begin,end=wall[-1]-2400,wall[-1]-500
        log=(folder/"Controls.log").read_text(errors="replace")
        if "going back to PlayerWalking" not in log or "unpausing game" not in log:
            raise ValueError("POSTAL 2 did not leave the map.")
    else:
        first=next(i for i,r in frames.items() if int(r["world_draws"]))
        begin,end=wall[first]+1000,wall[first]+2900
    take=[i for i in states if i<len(wall) and begin<=wall[i]<=end]
    if len(take)<6:
        raise ValueError(f"Only {len(take)} sample pairs at {key}.")
    for i in take:
        r=frames[i]
        pose=np.array([float(r[a]) for a in ("eye_x","eye_y","eye_z","forward_x","forward_y","forward_z")])
        if max(abs(pose-CASES[key][2]))>.01:
            raise ValueError(f"Wrong viewpoint {key} {i} {pose}")
        if states[i][1:3]!=["0","1"] or r["applied"]!="1" or r["screen_only"]!="0" or r["view"]!="0":
            raise ValueError(f"Wrong technique or mode at frame {i}")
    return take


def summarize(pairs):
    uniform,material,matte,terms=[v.astype("f4") for v in pairs.transpose(1,0,2,3,4)]
    valid=terms[:,:,:,2]>204
    if valid.mean()<.60:
        raise RuntimeError(f"Insufficient floor coverage {valid.mean():.1%}")
    if min((uniform-matte)[valid].min(),(material-matte)[valid].min()) < -1:
        raise RuntimeError("Invalid paired data or blocked output.")
    # Number of 8-bit levels added in the display-referred RGB output.
    am=(uniform-matte)[valid].mean()
    bm=(material-matte)[valid].mean()
    if am<=.01:
        raise RuntimeError("Reference specular signal too small.")
    return dict(frames=len(pairs), floor_fraction=float(valid.mean()), floor_samples=int(valid.sum()),
                mean_gain=float(terms[valid][:,0].mean()/255),
                mean_roughness=float(terms[valid][:,1].mean()/255),
                uniform_specular_rgb=float(am), adapted_specular_rgb=float(bm),
                retained_pct=float(100*bm/am))


def extract(folder,out,key):
    take=selected(out,key)
    x0,y0,x1,y1=CASES[key][1]
    samples=[]
    for i in take:
        with Image.open(folder/f"{i:05d}-lit.ppm") as f:
            image=np.asarray(f)
        if image.shape!=(720,1280,3):
            raise RuntimeError("Expected native resolution")
        quartet=np.stack([image[y::2,x::2] for y in range(2) for x in range(2)])
        samples.append(quartet[:,y0:y1,x0:x1].copy())
        if i==take[len(take)//2]:
            for tag,rgb in zip(("uniform","adapted","no-specular","terms"),quartet):
                Image.fromarray(rgb).save(out/f"{tag}.png")
            with Image.open(folder/f"{i:05d}-raw.ppm") as f:
                Image.fromarray(np.asarray(f)[::2,::2]).save(out/"input.png")
    data=np.asarray(samples)
    np.savez_compressed(out/"evidence.npz",pairs=data,frames=take)
    result=summarize(data)
    result.update(case=key, map=CASES[key][0],rect=CASES[key][1],pose=CASES[key][2], frame_ids=take)
    write_json(out/"metrics.json",result)
    print(result, flush=True)
    return result


def capture(output,key,source):
    print("Measuring",key,flush=True)
    out=output/key
    out.mkdir()
    postal=key=="soil"
    game="postal2" if postal else "openarena"
    parent=release.POSTAL/"unpacked" if postal else out
    with tempfile.TemporaryDirectory(dir=parent,prefix="material-") as tmp:
        folder=Path(tmp)
        cmd=stage(game,folder,out,demo=CASES[key][0])
        if postal:
            cmd.append("-forcelogflush")
        fx=folder/("effects" if postal else "rt_shaders")/"ArenaLighting.fx"
        fx.write_bytes(source)
        shutil.copyfile(CAPTURE,folder/"sampling.addon32")
        shutil.copyfile(release.BUILD/"tests/observe.addon32",folder/"observe.addon32")
        env=release.environment()
        env.update(F3_OBSERVE=str(out/"observed.csv"),OA_RT_METRICS=str(out/"frames.csv"),
                   OA_COMPARE_CAPTURE=str(folder))
        info=subprocess.STARTUPINFO()
        info.dwFlags|=subprocess.STARTF_USESHOWWINDOW
        info.wShowWindow=0
        inputs=[fx,Path(cmd[0]),folder/"opengl32.dll",*folder.glob("*.addon32"),
                folder/("hybrid.ini" if postal else "02-Hybrid.ini")]
        inputs.extend([folder/"F3User.ini",folder/"F3Game.ini",release.POSTAL/"unpacked/Maps/suburbs-demo.fuk"] if postal
                      else [release.OA/"results"/("ab_"+CASES[key][0]+".dm_71")])
        write_json(out/"inputs.json",{f.name:release.digest(f) for f in inputs})
        proc=subprocess.Popen(cmd,cwd=folder,env=env,startupinfo=None if postal else info)
        try:
            if postal:
                postal_gameplay(proc,folder,out)
            else:
                wait_ready(proc,out/"observed.csv")
                proc.wait(timeout=55)
        finally:
            close(proc)
            for name in ("ReShade.log","Controls.log","states.csv","profile/baseoa/qconsole.log"):
                if (folder/name).exists():
                    shutil.copyfile(folder/name,out/Path(name).name)
        if proc.returncode or "Failed to compile" in (out/"ReShade.log").read_text(errors="replace"):
            raise RuntimeError("Material diagnostic failed to load")
        if postal:
            confirm_postal_gameplay(out)
        return extract(folder,out,key)


def board(output,results):
    canvas=Image.new("RGB",(1320,74+len(results)*270),"#111a24")
    d=ImageDraw.Draw(canvas)
    font=ImageFont.truetype("C:/Windows/Fonts/segoeui.ttf",17)
    heading=ImageFont.truetype("C:/Windows/Fonts/segoeuib.ttf",20)
    d.text((16,8),"F3   /   Material response on the same frame",font=heading)
    for i,label in enumerate(("Game input and sample region","Uniform response","Estimated material response","Specular gain  /  brighter = higher")):
        d.text((16+325*i,42),label,font=font)
    for i,(key,row) in enumerate(results.items()):
        y=74+i*270
        tags=("input","uniform","adapted","terms")
        for j,tag in enumerate(tags):
            with Image.open(output/key/(tag+".png")) as f:
                img=f.convert("RGB")
            if tag=="input":
                ImageDraw.Draw(img).rectangle(row["rect"], outline="#fff966",width=3)
            if tag=="terms":
                v=np.asarray(img,dtype="f4")
                data=np.where(v[:,:,2]>204,v[:,:,0],0)
                img=Image.fromarray(data.astype("uint8")).convert("RGB")
            canvas.paste(img.resize((314,177),Image.Resampling.LANCZOS),(16+325*j,y))
        label={"metal":"OpenArena   /   metal tread","stone":"OpenArena   /   stone tiles","soil":"POSTAL 2   /   dirt yard"}[key]
        d.text((16,y+187),label,font=heading)
        d.text((341,y+189),f"Specular RGB +{row['uniform_specular_rgb']:.2f} levels",font=font)
        d.text((666,y+189),f"Specular RGB +{row['adapted_specular_rgb']:.2f} levels",font=font)
        d.text((991,y+189),f"Mean gain {row['mean_gain']:.3f}",font=font)
        d.text((16,y+222),f"{row['frames']} paired frames   /   {row['retained_pct']:.1f}% of the uniform reflection signal retained in the selected floor region",font=font,fill="#96bacd")
    canvas.save(output/"materials.png")


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output",required=True,type=Path)
    parser.add_argument("--cases",nargs="+",choices=CASES,default=list(CASES))
    parser.add_argument("--dry-run",action="store_true")
    args=parser.parse_args()
    folder=args.output.resolve()
    if folder.exists() or len(str(folder))>150 or len(set(args.cases))!=len(args.cases):
        parser.error("Choose a new short output folder and specify each case once.")
    text=release.CORE.read_text(encoding="utf8")
    source=instrument(text).encode("utf8")
    if args.dry_run:
        print("Material diagnostic generated",len(source),"bytes")
        return
    folder.mkdir(parents=True)
    (folder/"diagnostic.fx").write_bytes(source)
    info={"shader":release.digest(release.CORE),"script":release.digest(Path(__file__)),
          "method":"2x2 same-frame lanes at the same UV. P2 with uniform mirror response vs P2 with material estimation. Independent gloss histories, shared diffuse and geometry. Reference lane removes all specular. Fourth lane encodes gain, roughness and floor weight.",
          "sample":"Mean RGB output above reference in the specified 640x360 crop, accepting pre-material floor weights > 0.8. Visual labels, no ground-truth material map. One run per view.",
          "cases":{name:CASES[name] for name in args.cases}}
    write_json(folder/"protocol.json",info)
    results={key:capture(folder,key,source) for key in args.cases}
    if info["shader"]!=release.digest(release.CORE):
        raise RuntimeError("Source changed during measurement")
    write_json(folder/"metrics.json",results)
    board(folder,results)


if __name__=="__main__":
    main()
