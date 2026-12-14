"""Compare P1, P2 and F7 using the calibrated panel experiment's saved matrices."""
import argparse
import csv
import hashlib
import json
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
try:
    import numpy as np
    from PIL import Image, ImageDraw, ImageFont
except ModuleNotFoundError:
    python = HERE.parents[2] / "dlss5_stereo_pilot/.venv/Scripts/python.exe"
    if __name__ != "__main__" or not python.is_file() or python.resolve() == Path(sys.executable).resolve():
        raise
    raise SystemExit(subprocess.call([str(python), "-B", str(Path(__file__).resolve()), *sys.argv[1:]]))

sys.path.insert(0, str(HERE.parent / "openarena"))
import measurement as panel


MODES = {"p1": "P1   /   Voxel baseline", "new": "P2   /   Surface cache", "f7": "F7   /   Screen only"}
THRESHOLDS = (1, 2, 4, 8)
P1_HASH = "4f259ffa0df9d8fce4724f06183347f7f8484b8d59e09ef52f53dfddcb3f3d85"
BOUNDS = (214, 50, 426, 170)


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def shape_metrics(signal, floor, truth, threshold):
    """Threshold across the entire valid floor, including distant false positives."""
    detected = floor & (signal >= threshold)
    tp = int((truth & detected).sum())
    fp = int((detected & ~truth).sum())
    n = int(truth.sum())
    ty, tx = np.mean(np.nonzero(truth), axis=1)
    x = np.nonzero(detected)[1]
    y = np.nonzero(detected)[0]
    weights = signal[detected].astype("f8")
    metrics = dict(tp=tp, fp=fp, fn=n-tp, coverage=tp/n, iou=tp/(n+fp),
                   leakage=fp/(tp+fp) if tp+fp else None, fpr=fp/int((floor & ~truth).sum()),
                   outside_signal_fraction=float(weights[~truth[detected]].sum()/weights.sum()) if tp+fp else None,
                   target_x_px=float(tx), target_y_px=float(ty))
    for prefix, w in (("",None), ("weighted_",weights)):
        dx = float(np.average(x,weights=w)-tx) if tp+fp else None
        dy = float(np.average(y,weights=w)-ty) if tp+fp else None
        metrics.update({prefix+"dx_px":dx, prefix+"dy_px":dy, prefix+"offset_px":
                        float(np.hypot(dx,dy)) if tp+fp else None})
    return metrics


def measure_shape(signal, floor, truth, near, threshold):
    # The original P1 calibration already defined "near" in projected world
    # coordinates. Keep this fixed region independent of the measured response.
    global_metrics=shape_metrics(signal,floor,truth,threshold)
    local=shape_metrics(signal,truth|near,truth,threshold)
    global_metrics.update({"local_"+k:v for k,v in local.items() if not k.startswith("target_")})
    global_metrics["far_detections"]=global_metrics["fp"]-local["fp"]
    return global_metrics


def check_run(root, mode, lamp, spec):
    """Validate actual observed states, pose and temporal windows in all four conditions."""
    key = f"{mode}_{lamp}_{spec}"
    folder = root / key
    index = read(root / "samples" / (key+".json"))
    paired="paired_lane" in index
    if paired:
        if index["paired_lane"]!=1-spec:
            raise ValueError("Mislabeled same-frame branch")
        folder=root/f"{mode}_{lamp}"
        expected=read(root/"metrics.json")["diagnostic_sha256"][mode]
        if digest(folder/"ArenaLighting.fx")!=expected:
            raise ValueError("Diagnostic shader differs from measurement.")
    with (folder/"frames.csv").open() as stream:
        frames = {int(row["frame"]):row for row in csv.DictReader(stream)}
    with (folder/"states.csv").open() as stream:
        states = {int(row[0]):tuple(map(int,row[1:4])) for row in csv.reader(stream)}
    rows = np.loadtxt(folder/"poses.csv",delimiter=",",ndmin=2)
    if rows.shape[1]!=27 or not np.isfinite(rows).all():
        raise ValueError(f"{key} has invalid pose samples.")
    tilt, windows = panel.groups(rows[rows[:,21]>.5],frames)
    elapsed = np.cumsum([float(frames[i]["ms"])*.001 for i in range(max(frames)+1)])
    check = {}
    for stage, samples in windows.items():
        ids = samples[:,0].astype(int)
        if len(ids)<4 or ids.tolist()!=index[stage]["sample_frames"] or len(ids)!=index[stage]["count"]:
            raise ValueError(f"Inconsistent frame selection for {key} {stage}")
        if ids[len(ids)//2]!=index[stage]["frame"]:
            raise ValueError(f"Midpoint sample differs for {key} {stage}")
        for row in samples:
            n = int(row[0])
            panel.check_state(row,frames[n],states[n],mode,1 if paired else spec)
        if stage=="warm":
            continue
        horizontal = stage=="visible"
        world,_,target,_ = panel.geometry(horizontal)
        ty,tx = np.nonzero(target)
        worst = 0.
        for row in samples:
            u,v,valid = panel.project(row,world[target])
            if not valid.all():
                raise ValueError(f"{key} {stage} target was clipped.")
            worst = max(worst,float(np.hypot(tx-u,ty-v).max()))
        seconds = elapsed[ids] - elapsed[tilt]
        check[stage] = dict(samples=len(ids),max_reprojection_px=worst,frame=int(ids[len(ids)//2]),
                            first_sequence=int(samples[0,24]),first_frame=int(ids[0]))
        if not horizontal:
            endpoints = [float(seconds[0]),float(seconds[-1])]
            np.testing.assert_allclose(endpoints,index[stage]["seconds_since_tilt"],atol=.0001)
            check[stage].update(window_s=endpoints, midpoint_s=float(seconds[len(seconds)//2]))
    return key,check


def pairing(root):
    checks = dict(check_run(root,m,l,s) for m in MODES for l in ("on","off") for s in (0,1))
    result = {}
    for stage in panel.STAGES:
        records = [x[stage] for x in checks.values()]
        max_shift = max(r["max_reprojection_px"] for r in records)
        info = {"max_reprojection_px":max_shift, "samples_per_case":sorted({r["samples"] for r in records})}
        info["initial_sequence_by_condition"]={name:row[stage]["first_sequence"] for name,row in checks.items()}
        info["same_sequence_lit_and_matte"]={
            m:all(checks[f"{m}_{lamp}_0"][stage]["first_sequence"]==
                  checks[f"{m}_{lamp}_1"][stage]["first_sequence"] for lamp in ("on","off"))
            for m in MODES}
        if stage in panel.RANGES:
            limits = np.array([x["window_s"] for x in records])
            overlap = [float(limits[:,0].max()),float(limits[:,1].min())]
            midpoint_spread = float(np.ptp([x["midpoint_s"] for x in records]))
            endpoints_spread = float(np.ptp(limits,axis=0).max())
            info.update(shared_interval_s=overlap, window_end_spread_s=endpoints_spread,
                        midpoint_spread_s=midpoint_spread,
                        comparable=bool(max_shift<=.5 and overlap[0]<overlap[1] and
                                        endpoints_spread<=.10 and midpoint_spread<=.10))
        else:
            info.update(comparable=bool(max_shift<=5),alignment="Individual samples reprojected to a common floor pose.")
        result[stage]=info
    raw=[]
    for mode in MODES:
        with Image.open(root/"samples"/f"{mode}-early-raw.png") as im:
            raw.append(np.array(im.crop(BOUNDS),dtype="i2"))
    result["early"]["raw_crop_max_channel_difference"] = int(np.ptp(raw,axis=0).max())
    return {"by_stage":result,"runs":checks}


def draw_figure(root, report, signals):
    """Keep the game captures and derived diagnostics in separate rows."""
    canvas = Image.new("RGB",(1400,970),"#0D1621")
    d = ImageDraw.Draw(canvas)
    fg,muted,accent = "#F4F8FD","#ABC1D4","#62E8D5"
    def text(x,y,s,size,color=fg,bold=False):
        font=ImageFont.truetype("C:/Windows/Fonts/"+("segoeuib" if bold else "segoeui")+".ttf",size)
        d.text((x,y),s,font=font,fill=color)
    def pct(x):
        return "n/a" if x is None else f"{x:.1%}"
    def px(x):
        return "n/a" if x is None else f"{x:.2f} px"

    text(40,20,"Where does the off-screen reflection land?",38,bold=True)
    text(42,78,"OpenArena   /   Matched floor view after the camera turns away from the red panel",22,muted)
    d.line((40,128,1360,128),"#304459")
    _,floor,truth,_ = panel.geometry(False)
    interior = truth.copy()
    interior[1:-1,1:-1] &= truth[:-2,1:-1]&truth[2:,1:-1]&truth[1:-1,:-2]&truth[1:-1,2:]
    edge = truth & ~interior
    for i,(mode,title) in enumerate(MODES.items()):
        x=40+448*i
        text(x,143,title,24,accent if mode=="new" else fg,True)
        with Image.open(root/"samples"/f"{mode}-early-lit.png") as im:
            canvas.paste(im.crop(BOUNDS).resize((424,240), Image.Resampling.NEAREST),(x,188))
        image=np.clip(np.where(floor,signals[mode],0)/24,0,1)
        hue=np.stack((np.interp(image,[0,.42,1],[6,201,255]),
                      np.interp(image,[0,.42,1],[10,62,218]),
                      np.interp(image,[0,.42,1],[17,39,109])),axis=-1).astype("u1")
        hue[edge]=[98,232,213]
        canvas.paste(Image.fromarray(hue).crop(BOUNDS).resize((424,240),Image.Resampling.NEAREST),(x,438))
        m=report["windows"]["early"][mode]["thresholds"]["2"]
        if m["local_dx_px"] is not None:
            cx=x+2*(m["target_x_px"]+m["local_dx_px"]-BOUNDS[0])+1
            cy=438+2*(m["target_y_px"]+m["local_dy_px"]-BOUNDS[1])+1
            if x+9<cx<x+415 and 447<cy<669:
                for c,w in [("#060B12",5),("#FFFFFF",2)]:
                    d.line((cx-7,cy,cx+7,cy),c,width=w)
                    d.line((cx,cy-7,cx,cy+7),c,width=w)
        text(x,691,f"IoU   {m['iou']:.3f}     /     Coverage   {pct(m['coverage'])}",21,fg,True)
        text(x,725,f"Full offset   {px(m['offset_px'])}     /     Spill   {pct(m['leakage'])}",19,muted)
        text(x,757,f"Local offset   {px(m['local_offset_px'])}",19,accent)
    d.line((40,814,1360,814),"#304459")
    text(40,832,"Top row shows game captures. Below, warm colors mark the isolated red reflection on a shared 0–24 scale.",20)
    text(40,867,"The cyan outline is the projected target. The cross marks the centroid inside the original calibration neighborhood.",20,accent)
    status=report["pairing"]["by_stage"]["early"]["comparable"]
    note="No detection leaves spill and centroid undefined." if status else "Timing or camera mismatch. Treat this comparison as exploratory."
    text(40,902,"IoU and spill use the entire valid floor at a threshold of 2 levels. "+note,19,muted if status else "#FFAD74")
    return canvas


def compare(root):
    report=read(root/"metrics.json")
    sha=report["sha256"]
    if sha["p1"]!=P1_HASH or sha["new"]!=sha["f7"] or sha["new"]==sha["p1"]:
        raise ValueError("Expected the pinned P1 build and identical P2/F7 shader hashes.")
    result={"sha256":sha,"pairing":pairing(root),"windows":{},
            "definitions":{"projection":"640 x 360 readback. x increases to the right and y down.",
             "signal":"R-G lamp contrast with specular on minus R-G lamp contrast with specular off, after subtracting raw input.",
             "thresholds":"Detect pixels at or above the given level across the full valid floor mask. Primary threshold 2.",
             "leakage":"FP / (TP + FP), the fraction of detections outside the projected reflection. Undefined if no detections.",
             "fpr":"FP / all negative floor pixels.",
             "offset_px":"Euclidean distance between binary detection centroid and target centroid. Weighted variant uses positive detected signal as mass.",
             "local":"Same metrics inside the original calibrated target + near region, not a fitted crop. The previous map projects the floor rays onto the lamp plane and retains |y| < 84, 78 < z < 382.",
             "phase":"The same pose need not imply the same random sequence. Differing phases can contaminate low thresholds through residual diffuse noise.",
             "pairing":"Across all 12 conditions, require maximum projected shift <=0.5 px before alignment on downward views, common time overlap, start/end and midpoint spread <=100 ms. Visible control allows <=5 px corrected by reprojection.",
             "scope":"One run per condition. Frame indices can differ. Means recomputed from the stored per-condition maps, not from discarded individual frames."}}
    signals={}
    rows=[]
    for stage in panel.STAGES:
        window=result["windows"][stage]={}
        _,floor,_,near=panel.geometry(stage=="visible")
        for mode in MODES:
            metrics,signal,truth=panel.score(root/"samples",mode,stage)
            if not np.isfinite(signal).all():
                raise ValueError("Invalid signal")
            for field,val in metrics.items():
                np.testing.assert_allclose(val,report["windows"][stage][mode][field],rtol=1e-6,atol=1e-7)
            thresholds={}
            for threshold in THRESHOLDS:
                data=measure_shape(signal,floor,truth,near,threshold)
                thresholds[str(threshold)]=data
                rows.append(dict(stage=stage,mode=mode,threshold=threshold,**data))
            for field in ("iou","coverage"):
                np.testing.assert_allclose(metrics[field],thresholds["2"][field])
            window[mode]={**metrics,"thresholds":thresholds}
            if stage=="early":
                signals[mode]=signal
        baseline=window["p1"]["thresholds"]["2"]
        candidate=window["new"]["thresholds"]["2"]
        window["p2_minus_p1"]={k:(candidate[k]-baseline[k] if baseline[k] is not None and candidate[k] is not None else None)
                               for k in ("iou","coverage","leakage","offset_px","weighted_offset_px","fp",
                                         "local_offset_px","local_weighted_offset_px","local_iou","far_detections")}
    result["sources"]={p.relative_to(root).as_posix():digest(p) for p in sorted(root.rglob("*"))
                       if p.is_file() and p.suffix in (".json",".npz",".csv",".png")}
    return result,rows,draw_figure(root,result,signals)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input",type=Path,required=True)
    parser.add_argument("--output",type=Path,required=True)
    args=parser.parse_args()
    source,dest=args.input.resolve(),args.output.resolve()
    if dest.exists() or dest.is_relative_to(source):
        parser.error("Use a new output directory outside the source experiment.")
    report,rows,chart=compare(source)
    dest.mkdir(parents=True)
    (dest/"comparison.json").write_text(json.dumps(report,indent=2,allow_nan=False),encoding="utf8")
    with (dest/"sensitivity.csv").open("x",newline="") as stream:
        writer=csv.DictWriter(stream,fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    chart.save(dest/"comparison.png")
    print(report["pairing"]["by_stage"]["early"])
    print(report["windows"]["early"]["p2_minus_p1"])
