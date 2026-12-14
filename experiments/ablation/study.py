"""Four live OA denoiser ablations and a same-frame history shutoff test."""
import argparse
import csv
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import zipfile

import numpy as np
from PIL import Image, ImageDraw, ImageFont

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "openarena"))
import run as room
import measurement

PROBE = HERE / "build/paired.addon32"
FLAGS = {"A": (0,0,0), "B": (1,0,0), "C": (1,1,0), "D": (1,1,1)}
PRE, POST = 48, 60
CUT = -.008
THRESHOLD = 2.
ROUTE = """set bot_enable 0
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
wait 350
set cl_pitchspeed 500
+lookdown
wait 40
-lookdown
wait 220
quit
"""


def shader(key):
    text = room.CORE.read_text(encoding="utf-8-sig")
    flags = ""
    for name, value in zip(("TEMPORAL", "SPATIAL", "ADAPTIVE"), FLAGS[key]):
        if f"#ifndef F3_{name}" not in text:
            raise RuntimeError(f"Missing shader switch {name}")
        flags += f"#define F3_{name} {value}\n"
    changes = [
        # Cut all NEW mirror input, including the legitimate world fallback,
        # immediately before the real temporal denoiser. Preserve the history.
        ("o.gloss.rgb=reflected*floorWeight;",
         f"o.gloss.rgb=reflected*floorWeight;\n        if(Forward.z<{CUT}) o.gloss.rgb=0.;"),
        # Two output samples per 2x2 readback block, at the SAME game UV.
        ("float4 original=tex2Dlod(ColorS,float4(uv,0,0));",
         """float pairIndex=floor(sv.x*.5);
    bool baseline=floor(sv.x)>2.*pairIndex;
    uv.x=(2.*pairIndex+.5)*Pixel.x;
    float4 original=tex2Dlod(ColorS,float4(uv,0,0));"""),
        ("float3 specular=ReflectionAmount*gloss.rgb;",
         "float3 specular=ReflectionAmount*gloss.rgb;\n    if(baseline) specular=0.;"),
    ]
    for old, new in changes:
        if text.count(old) != 1:
            raise RuntimeError(f"Unexpected F3 source near {old}")
        text = text.replace(old,new)
    return flags + text


def place_camera(dest):
    # Only change spawn X and shorten the title to preserve every BSP offset.
    with zipfile.ZipFile(room.ROOM/"offscreen-room.pk3") as src, zipfile.ZipFile(dest,"w",zipfile.ZIP_DEFLATED) as out:
        for name in src.namelist():
            data = src.read(name)
            if name=="maps/panel_on.bsp":
                moved = data.replace(b"Off-screen panel test",b"Paired panel study",1)
                moved = moved.replace(b'"origin" "0 0 28"',b'"origin" "-380 0 28"',1)
                if len(moved)!=len(data) or moved[300:]!=data[300:] or moved==data:
                    raise RuntimeError("Unexpected BSP spawn.")
                data = moved
            out.writestr(name,data)


def expected(row):
    # Analytical floor-mirror image of the panel corners. The entire pitch
    # path uses the calibrated 110 degree FOV and the same fixed eye.
    eyex, eyey, eyez = row[1:4]
    if max(abs(eyex+380),abs(eyey),abs(eyez-50.125)) > .01:
        raise RuntimeError(f"Unexpected eye at frame {row[0]}: {row[1:4]}")
    panel = np.array([[84,y,-z] for y in [-42,42] for z in [154,306]])
    u,v,valid = measurement.project(row,panel)
    if not valid.all():
        raise RuntimeError("Mirror target clipped.")
    # Ignore the outer quarter of the panel where edge uncertainty dominates.
    return (slice(int(np.ceil(v.min()+.25*(v.max()-v.min()))),int(np.floor(v.max()-.25*(v.max()-v.min())))+1),
            slice(int(np.ceil(320-.5*min(abs(u-319.75)))),int(np.floor(320+.5*min(abs(u-319.75))))+1))


def edge_width(profile):
    # Average independent 10-90% crossings on the two sides of the
    # temporally averaged red reflection. Width in 640-wide readback pixels.
    widths=[]
    for side in (profile[320:370],profile[319:269:-1]):
        lo, hi = side[-10:].mean(),side[:8].mean()
        if hi-lo < 20:
            raise RuntimeError("Insufficient edge contrast.")
        t=(side-lo)/(hi-lo)
        def crossing(a):
            n=int(np.flatnonzero(t<a)[0])
            if not n:
                raise RuntimeError("Missing plateau at the reflection edge.")
            return n-1+(t[n-1]-a)/(t[n-1]-t[n])
        widths.append(crossing(.1)-crossing(.9))
    return float(np.mean(widths))


def inspect(folder, out, key):
    with (folder/"frames.csv").open() as stream:
        frames={int(r["frame"]):r for r in csv.DictReader(stream)}
    poses = np.loadtxt(folder/"poses.csv", delimiter=",", ndmin=2)
    poses={int(r[0]):r for r in poses if r[21]>.5}
    with (folder/"states.csv").open() as stream:
        states={int(r[0]):r[1:3] for r in csv.reader(stream)}
    cut=next(i for i,r in poses.items() if r[15]<CUT and abs(r[1]+380)<.01)
    seq=list(range(cut-PRE,cut+POST))
    pre, means, diffs, rows=[],[],[],[]
    samples={}
    bad_frames=[]
    for n in seq:
        a=n-cut
        p,r=poses[n],frames[n]
        if (states[n]!=["0","1"] or r["applied"]!="1" or r["screen_only"]!="0" or r["view"]!="0"
            or abs(p[26]-.65)>.0001 or (p[15]<CUT)!=(a>=0) or int(p[24])!=n%4096
            or (a<0 and abs(p[15])>.0001) or not p[22]):
            raise RuntimeError(f"Camera, history or mode mismatch at {n}.")
        with Image.open(folder/f"{n:05d}-lit.ppm") as f:
            pair=np.asarray(f)
        if pair.shape!=(360,1280,3):
            raise RuntimeError("Expected paired readback.")
        lit=pair[:,::2]
        ref=pair[:,1::2]
        d=lit[...,0].astype("i2")-ref[...,0]
        y,x=expected(p)
        # ReShade's splash text is drawn over the paired result after our
        # shader. It does not share the shader's adjacent-pixel convention.
        # Keep its location and a full diagnostic image, but reject a sample
        # if any frame fails in any region used to calculate a statistic.
        if y.start<70 or x.start<250 or x.stop>390:
            raise RuntimeError(f"Projected target outside evidence crop at {n}.")
        if d.min() < -1:
            yy,xx=np.nonzero(d< -1)
            mins=[d[y,x].min()]
            if a<0:
                mins.extend([d[210:350,150:490].min(),d[y,270:370].min()])
            bad_frames.append(dict(frame=n, min_red=int(d.min()), min_measured_red=int(min(mins)),
                                   count=int(len(yy)), y_range=[int(yy.min()),int(yy.max())],
                                   x_range=[int(xx.min()),int(xx.max())]))
            if len(bad_frames)==1 or min(mins)< -1:
                Image.fromarray(pair).save(out/f"paired-issues-{n}.png")
            if min(mins)< -1:
                (out/"paired-issues.json").write_text(json.dumps(bad_frames,indent=2))
                raise RuntimeError(f"Matched signal went negative in a measured region: {bad_frames[-1]}")
        residual=float(d[y,x].mean())
        rows.append([a,n,float(p[15]),x.start,x.stop,y.start,y.stop,residual])
        # Save the original paired evidence around the moving mirror target.
        diffs.append(d[70:,250:390].copy())
        if a<0:
            raw=measurement.pixels(folder,p,"raw").astype("u1")
            if a==-PRE:
                source=raw
                Image.fromarray(raw).save(out/"raw.png")
            if not np.array_equal(source[210:350,150:490],raw[210:350,150:490]):
                Image.fromarray(raw).save(out/f"unstable-source-{n}.png")
                raise RuntimeError("Unshaded game input changed in the static floor mask.")
            pre.append(lit[210:350,150:490].copy())
            means.append(d[y].mean(axis=0))
        if a in (-1,0,5,10,20,40,POST-1):
            suffix="static" if a==-1 else f"cut{a:02d}"
            for name,data in [("lit",lit),("control",ref)]:
                Image.fromarray(data).save(out/f"{suffix}-{name}.png")
            samples[a]=lit.copy()
    (out/"paired-issues.json").write_text(json.dumps(bad_frames,indent=2))
    with (out/"history.csv").open("x",newline="") as stream:
        writer=csv.writer(stream)
        writer.writerow(["relative_frame","frame","forward_z","x0","x1","y0","y1","red_lit_minus_control"])
        writer.writerows(rows)
    pre=np.asarray(pre)
    diffs=np.asarray(diffs,dtype="i2")
    np.savez_compressed(out/"evidence.npz",static_floor_rgb=pre,mirror_red_delta=diffs,edge_profiles=means)
    sigma=pre.std(axis=0,ddof=1)
    noise=float(sigma.mean())
    width=edge_width(np.mean(means,axis=0))
    signal=np.array([r[-1] for r in rows])
    warm=float(signal[:PRE].mean())
    pulse=signal[PRE:]
    if warm<30 or (key=="A" and np.max(np.abs(pulse))>.01):
        raise RuntimeError("Missing warm input or nonzero no-history control.")
    disabled=np.flatnonzero(pulse>=THRESHOLD)
    duration=int(disabled[-1]+1) if len(disabled) else 0
    if duration>POST-3:
        raise RuntimeError("Observation window too short to estimate settling.")
    trajectory=np.array([r[2] for r in rows])
    if not (-.95<trajectory[-1]<-.12) or np.ptp(trajectory[-10:])>.001:
        raise RuntimeError("Insufficient turn or no final hold.")
    info={"key":key,"flags":FLAGS[key],"cut_frame":cut,"observed_motion_frames":int((np.abs(np.diff(trajectory))>.0001).sum()),
          "pitch_degrees":float(np.degrees(np.arcsin(-trajectory[-1]))),
          "static_rgb_sigma":noise,"edge_10_90_width_px":width,"warm_specular_red":warm,
          "first_cut_red":float(pulse[0]),"residual_frames":duration,"red_level_frames":float(pulse.sum())}
    (out/"metrics.json").write_text(json.dumps(info,indent=2),encoding="utf8")
    print(json.dumps(info),flush=True)
    return info,trajectory,sigma,pulse,samples[5],rows[PRE+5]


def run_case(output,key):
    print("Capturing",key,flush=True)
    out=output/key
    out.mkdir()
    with tempfile.TemporaryDirectory(dir=output,prefix="qa-") as tmp:
        folder=Path(tmp)
        room.prepare(folder,"new","on",True)
        base=folder/"profile/baseoa"
        place_camera(base/"zz_offscreen.pk3")
        (base/"test.cfg").write_text(ROUTE,encoding="ascii")
        runtime=folder/"runtime"
        shutil.copyfile(PROBE,runtime/"probe.addon32")
        fx=runtime/"rt_shaders/ArenaLighting.fx"
        fx.write_text(shader(key),encoding="utf8")
        try:
            room.launch(folder,"new")
            return inspect(folder,out,key)
        finally:
            for name in ("frames.csv","poses.csv","states.csv","runtime/ReShade.log","runtime/active.ini",
                         "profile/baseoa/test.cfg","profile/baseoa/qconsole.log","runtime/rt_shaders/ArenaLighting.fx"):
                if (folder/name).exists():
                    shutil.copyfile(folder/name,out/Path(name).name)


def summarize(output,results):
    info={}
    board=Image.new("RGB",(1360,650),"#111b25")
    d=ImageDraw.Draw(board)
    font=ImageFont.truetype("C:/Windows/Fonts/segoeui.ttf",17)
    title=ImageFont.truetype("C:/Windows/Fonts/segoeuib.ttf",22)
    d.text((16,8),"OpenArena   /   Static reflection, noise map and controlled specular cutoff",font=title)
    for i,(key,(m,trajectory,sigma,pulse,shot,row)) in enumerate(results.items()):
        if np.max(abs(trajectory-results["A"][1]))>.001:
            raise RuntimeError("Trajectories differ between variants.")
        info[key]=m
        x=16+i*336
        label=["Raw samples","Temporal","Temporal + spatial","Full adaptive"][i]
        d.text((x,48),key+"    "+label,font=title)
        with Image.open(output/key/"static-lit.png") as lit:
            board.paste(lit.crop((160,210,480,350)),(x,84))
        heat=np.clip(sigma[:,10:-10].mean(axis=2)*20,0,255).astype("u1")
        board.paste(Image.fromarray(heat).convert("RGB"),(x,231))
        d.text((x,375),f"RGB SD {m['static_rgb_sigma']:.3f}   Edge {m['edge_10_90_width_px']:.2f} px",font=font)
        y=(row[5]+row[6])//2
        board.paste(Image.fromarray(shot).crop((160,y-60,480,y+60)),(x,411))
        d.text((x,535),f"After cutoff   /   {m['residual_frames']} frames",font=font)
    d.text((16,582),"Top: real static crop.  Middle: per-pixel temporal RGB standard deviation x 20.  Bottom: six frames into the diagnostic cutoff.",font=font)
    d.text((16,610),"Duration counts frames through the last mean red excess of at least 2 levels. This isolates history after an imposed input change.",font=font)
    board.save(output/"ablation.png")
    report={"results":info,"capture":"OpenArena 1280x720. Matched lit and no-specular output at 640x360 every frame.",
            "static":f"Mean across pixel/channel temporal sample SD in fixed floor crop [150:490,210:350], {PRE} consecutive frames, 8-bit RGB.",
            "edge":"Mean left/right 10-90% width of the stationary red reflection, averaged across time and middle panel rows. Lower is sharper.",
            "history":f"New specular RGB is zeroed before temporal filtering when Forward.z < {CUT}. The control removes specular at composition. Both use identical pixels, light, AO, camera and time. During cutoff their difference isolates old specular. Not an unmodified gameplay sequence.",
            "duration":f"Count through last frame at or above {THRESHOLD} mean 8-bit red levels on central projected mirror, requiring 3 settled frames in a {POST}-frame window.",
            "static_sd_reduction_A_to_D_pct":100*(1-info["D"]["static_rgb_sigma"]/info["A"]["static_rgb_sigma"])}
    (output/"metrics.json").write_text(json.dumps(report,indent=2),encoding="utf8")


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output",required=True,type=Path)
    parser.add_argument("--dry-run",action="store_true")
    args=parser.parse_args()
    out=args.output.resolve()
    if out.exists() or len(str(out))>165:
        parser.error("Use a short, new output directory.")
    for name in ("F3_SCREEN","F3_AUDIT","F3_MATRIX_LOG","F3_OBSERVE","F3_TIME_LOG"):
        os.environ.pop(name,None)
    hashes=room.inputs(["new"])["sha256"]
    for file in (PROBE,HERE/"study.py",HERE/"probe_source.py",HERE/"build.cmd"):
        hashes[file.relative_to(room.WORKSPACE).as_posix()]=room.digest(file)
    manifest={"flags":FLAGS,"sha256":hashes,"route":ROUTE,"settings":room.SETTINGS,
              "shader_text_sha256":{k:hashlib.sha256(shader(k).encode()).hexdigest() for k in FLAGS},
              "map_change":"Only the panel_on spawn changes from X=0 to X=-380. Shortened title keeps BSP offsets unchanged."}
    if args.dry_run:
        print(json.dumps(manifest,indent=2))
        return
    out.mkdir(parents=True)
    (out/"inputs.json").write_text(json.dumps(manifest,indent=2),encoding="utf8")
    results={k:run_case(out,k) for k in FLAGS}
    for path,h in hashes.items():
        if room.digest(room.WORKSPACE/path)!=h:
            raise RuntimeError(f"Changed during ablation: {path}")
    summarize(out,results)


if __name__=="__main__":
    main()
