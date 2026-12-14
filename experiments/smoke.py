"""Replay input to the owned game viewport and compare two independent state logs."""
from collections import Counter
import csv
import ctypes
from ctypes import wintypes
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import time

from release import OA, POSTAL, PRESETS, CORE, BUILD, environment


def viewport(pid):
    user = ctypes.windll.user32
    result = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL,wintypes.HWND,wintypes.LPARAM)
    def visit(hwnd, unused):
        owner = wintypes.DWORD()
        user.GetWindowThreadProcessId(hwnd,ctypes.byref(owner))
        if owner.value==pid:
            cls=ctypes.create_unicode_buffer(128)
            user.GetClassNameW(hwnd,cls,len(cls))
            if cls.value=="#32770":
                title=ctypes.create_unicode_buffer(128)
                user.GetWindowTextW(hwnd,title,len(title))
                if title.value=="Abnormal Exit":
                    user.PostMessageW(hwnd,0x111,7,0)
            if cls.value=="SDL_app" or "viewport" in cls.value.lower():
                result.append(hwnd)
        return True
    user.EnumWindows(visit,0)
    if len(result)==1:
        return result[0]


def wait_ready(proc, path):
    deadline=time.monotonic()+25
    while time.monotonic()<deadline and proc.poll() is None:
        hwnd=viewport(proc.pid)
        if hwnd and path.exists() and path.stat().st_size>500:
            return hwnd
        time.sleep(.08)
    raise RuntimeError(f"No viewport or empty log: {path.name}")


def close(proc):
    if proc.poll() is None:
        hwnd=viewport(proc.pid)
        if hwnd:
            ctypes.windll.user32.PostMessageW(hwnd,16,0,0)
        try:
            proc.wait(timeout=6)
        except subprocess.TimeoutExpired:
            proc.terminate()
            proc.wait()


def run_probe(cmd, dest, result, env):
    matrices=result/"matrices.csv"
    proc=subprocess.Popen(cmd,cwd=dest,env=env)
    try:
        wait_ready(proc,matrices)
        time.sleep(1.5)
    finally:
        close(proc)
        for name in ("Controls.log","ReShade.log"):
            if (dest/name).is_file():
                shutil.copyfile(dest/name,result/name)
    with matrices.open() as f:
        rows=list(csv.reader(f))
    if proc.returncode or not rows or any(len(row)!=40 for row in rows):
        raise RuntimeError("Missing or malformed projection and model-view matrix samples.")
    world=[r for r in rows if int(r[2])>=2 and float(r[19])==1 and float(r[8])>0]
    if len({r[0] for r in world})<2:
        raise RuntimeError("No repeated positive-Z world projections from OpenGLDrv.")
    report={"exit":proc.returncode,"rows":len(rows),"world_draws":len(world),
            "frames_sampled":len({r[0] for r in rows}),"columns":40}
    (result/"probe.json").write_text(json.dumps(report,indent=2))
    print(report)


def config(source, dest, overrides):
    lines=source.read_text(encoding="utf-8-sig").splitlines()
    for i,line in enumerate(lines):
        key=line.partition("=")[0]
        if key in overrides:
            lines[i]=f"{key}={overrides[key]}"
    dest.write_text("\n".join(lines)+"\n",encoding="utf8")


def stage(game, folder, output, preset="02-Hybrid.ini", demo="oa_dm1", timing=False):
    presets=PRESETS/game
    updates={"AutoSavePreset":0, "ShowFPS":0, "NoEffectCache":1,
             "IntermediateCachePath":str(folder/"cache"),"SavePath":str(output)}
    if game=="openarena":
        for src in (OA/"Play").iterdir():
            if src.suffix.lower() in (".exe",".dll"):
                shutil.copyfile(src,folder/src.name)
        shaders=folder/"rt_shaders"
        shaders.mkdir()
        for name in ("dh_uber_rt.fx","ReShade.fxh"):
            shutil.copyfile(OA/"Play/rt_shaders"/name,shaders/name)
        shutil.copyfile(BUILD/game/"camera.addon32",folder/"camera.addon32")
        updates.update(TextureSearchPaths=str(OA/"Game/rt_shaders"),
                       StartupPresetPath=".\\"+preset,PresetPath=".\\"+preset,
                       PresetShortcutPaths=r".\01-Original.ini,.\02-Hybrid.ini,.\04-DH-Play.ini,.\05-DH-Classic.ini")
        base=folder/"profile/baseoa/demos"
        base.mkdir(parents=True)
        shutil.copyfile(OA/"results"/f"ab_{demo}.dm_71",base/f"ab_{demo}.dm_71")
        settings=dict(fs_basepath=OA/"Game",fs_homepath=folder/"profile",r_fullscreen=0,r_mode=-1,
                      r_customwidth=1280,r_customheight=720,r_ignorehwgamma=1,r_gamma=1.35,
                      r_swapInterval=0,net_enabled=0,sv_public=0,in_mouse=0,s_initsound=0,logfile=2,
                      com_introplayed=1,com_maxfps=0 if timing else 125,cg_draw2D=0,cg_drawGun=0,
                      timedemo=0,nextdemo="quit")
        cmd=[str(folder/"openarena.exe")]
        for key,value in settings.items():
            cmd.extend(["+set",key,str(value)])
        cmd.extend(["+demo","ab_"+demo])
    else:
        shutil.copytree(POSTAL/"unpacked/System",folder,dirs_exist_ok=True)
        shaders=folder/"effects"
        shaders.mkdir()
        shutil.copyfile(POSTAL/"unpacked/F3_Play/opengl32.dll",folder/"opengl32.dll")
        shutil.copyfile(BUILD/game/"postal.addon32",folder/"postal.addon32")
        cmd=[str(folder/"Postal2.exe"),"suburbs-demo.fuk","-windowed","-nosplash","-nointro",
             "-nosound","ini=F3Game.ini","userini=F3User.ini","log=Controls.log"]
    for src in presets.glob("*.ini"):
        if src.name!="ReShade.ini":
            shutil.copyfile(src,folder/src.name)
    shutil.copyfile(CORE,shaders/CORE.name)
    config(presets/"ReShade.ini",folder/"ReShade.ini",updates)
    shutil.copyfile(folder/"ReShade.ini",output/"ReShade.ini")
    return cmd


def check_status(game, output):
    with (output/"frames.csv").open() as file:
        rows=list(csv.DictReader(file))
        frames={int(r["frame"]):r for r in rows}
    if len(rows)!=len(frames):
        raise RuntimeError("Duplicate frame IDs in adapter log.")
    seen=set()
    last_screen=None
    counts=Counter()
    transitions=[]
    prior=None
    errors=[]
    with (output/"observed.csv").open() as file:
        for row in csv.DictReader(file):
            n=int(row["frame"])
            if row["valid"]!="1":
                continue
            if n in seen or n not in frames:
                errors.append(n)
                continue
            seen.add(n)
            actual=frames[n]
            enabled=row["f3"]=="1" and row["enabled"]=="1"
            if (int(actual["applied"])!=int(enabled) or int(row["seq"])!=n%4096 or
                any(row[k]!=actual[k] for k in ("screen_only","view"))):
                errors.append(n)
            mode="original"
            if enabled:
                mode="matte" if float(row["reflection"])==0 else "hybrid"
                if row["screen_only"]=="1": mode="screen"
                if row["view"]!="0": mode="debug"
            elif row["dh"]=="1":
                mode="dh_play" if row["dh_denoise"]=="1" else "dh_classic"
            counts[mode]+=1
            if prior!=mode:
                transitions.append([n,mode,int(row["history"])])
            if enabled and (prior in ("original","dh_play","dh_classic") or last_screen!=row["screen_only"]) and row["history"]!="0":
                errors.append(n)
            prior=mode
            last_screen=row["screen_only"]
    errors.extend(n for n,r in frames.items() if n not in seen and r["applied"]=="1")
    required={"original","hybrid","screen","debug"}
    required.update(["dh_play","dh_classic"] if game=="openarena" else ["matte"])
    report={"game":game,"matched":sum(counts.values()),"counts":dict(counts),
            "transitions_frame_mode_history":transitions,"mismatch_count":len(errors),
            "first_errors":errors[:10],"missing":[k for k in sorted(required) if counts[k]<4]}
    (output/"status.json").write_text(json.dumps(report,indent=2))
    print(report)
    if report["missing"] or errors:
        raise RuntimeError("Mode or frame-alignment check failed.")


def smoke(game, output):
    parent=POSTAL/"unpacked" if game=="postal2" else output
    with tempfile.TemporaryDirectory(dir=parent,prefix="f3-modes-") as name:
        folder=Path(name)
        cmd=stage(game,folder,output)
        shutil.copyfile(BUILD/"tests/observe.addon32",folder/"observe.addon32")
        env=environment()
        env.update(OA_RT_METRICS=str(output/"frames.csv"),F3_OBSERVE=str(output/"observed.csv"))
        info=subprocess.STARTUPINFO()
        info.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        info.wShowWindow=0
        proc=subprocess.Popen(cmd,cwd=folder,env=env,startupinfo=info)
        try:
            hwnd=wait_ready(proc,output/"observed.csv")
            time.sleep(.6)
            keys=[2,3,7,7,4]+([5] if game=="openarena" else [])+[3,8]
            for key in keys:
                if proc.poll() is not None or viewport(proc.pid)!=hwnd:
                    raise RuntimeError("Game viewport lost.")
                user=ctypes.windll.user32
                user.PostMessageW(hwnd,0x100,111+key,1)
                time.sleep(.09)
                user.PostMessageW(hwnd,0x101,111+key,0xC0000001)
                time.sleep(.41)
        finally:
            close(proc)
            for name in ("ReShade.log","stderr.txt","profile/baseoa/qconsole.log","Controls.log"):
                if (folder/name).exists():
                    shutil.copyfile(folder/name,output/Path(name).name)
        if proc.returncode:
            raise RuntimeError(f"{game} returned {proc.returncode}")
    check_status(game,output)
