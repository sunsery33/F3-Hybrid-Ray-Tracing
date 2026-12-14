"""Independent fixed-view OpenArena runs. Use the project venv and build.cmd."""
import argparse, csv, json, re, shutil, subprocess, sys, tempfile, time
from pathlib import Path
from statistics import mean, median
import numpy as np
from PIL import Image
HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parents[1]))
import release
from experiments.smoke import stage,close,viewport

MODES={"F2":"01-Original.ini","F3":"02-Hybrid.ini","F4":"04-DH-Play.ini","F7":"02-Hybrid.ini"}
MAPS=['oa_rpg3dm2','oa_dm1','oa_minia','oa_thor','am_spacecont','blitzkrieg3','am_underworks2','oa_dm5']
ALT={'blue':('oa_rpg3dm2','1088 128 215 135'),'hall':('oa_dm1','-560 768 55 0'),
     'space':('oa_ctf4ish','-2090 540 1595 -20'),'steps':('oa_rpg3dm2','-375 350 375 50')}
KEYS='eye_x eye_y eye_z forward_x forward_y forward_z'.split()
BURST=8
COUNT=640
def write(path,obj):
    path.write_text(json.dumps(obj,indent=2,allow_nan=False),encoding='utf8')
def read(path):
    with path.open(encoding='utf-8-sig',newline='') as h:
        rows=list(csv.DictReader(h))
        index={int(r['frame']): r for r in rows}
        assert len(rows)==len(index)
        return index
def pose(row):
    return [float(row[k]) for k in KEYS]
def validate(frames,obs,mode,n):
    f,o=frames[n],obs[n]
    assert float(f['ms'])>0 and int(f['world_draws'])>0
    assert o['valid']==o['enabled']=='1' and int(o['seq'])==n%4096
    assert f['view']==o['view']=='0' and int(f['screen_only'])==int(o['screen_only'])==(mode=='F7')
    assert int(o['f3'])==int(f['applied'])==(mode in ('F3','F7'))
    assert int(o['dh'])==int(o['dh_denoise'])==(mode=='F4')
    if o['f3']=='1':
        assert o['history']=='1' and float(o['reflection'])>0
def route(scene,kind):
    name,teleport=ALT.get(scene,(scene,None))
    ctf=name in ('oa_thor','oa_ctf4ish')
    position='team spectator'
    if teleport:
        position=('team red\nwait 100\n' if ctf else '')+'noclip\nsetviewpos '+teleport
    end='wait 570' if kind in ('scout','capture') else 'wait 480\nset com_maxfps 0\nwait 1650'
    return f"""unbind F2
unbind F3
unbind F4
set g_gametype {4 if ctf else 0}
set sv_maxclients 8
set bot_enable 0
set fraglimit 0
set timelimit 0
set cg_bobup 0
set cg_bobpitch 0
set cg_bobroll 0
set cg_drawCrosshair 0
set cg_fov 100
devmap {name}
wait 150
set fixedtime 16
{position}
{end}
quit
"""

def run(out,scene,mode,kind):
    out.mkdir(parents=True)
    shot=kind in ('scout','capture')
    with tempfile.TemporaryDirectory(dir=out) as d:
        game=Path(d)
        cmd=stage('openarena',game,out,MODES[mode])[:-2]
        for k in ('com_maxfpsUnfocused','com_maxfpsMinimized','sv_pure'):
            cmd+=['+set',k,'0']
        if shot: cmd[cmd.index('com_maxfps')+1]='50'
        cmd+=['+set','fixedtime','16','+exec','sample.cfg']
        (out/'sample.cfg').write_text(route(scene,kind),encoding='ascii')
        shutil.copyfile(out/'sample.cfg',game/'profile/baseoa/sample.cfg')
        env=release.environment()
        env.update(OA_RT_METRICS=str(out/'frames.csv'), F3_OBSERVE=str(out/'observed.csv'),F3_SCREEN=str(int(mode=='F7')))
        shutil.copyfile(release.BUILD/'tests/observe.addon32',game/'observe.addon32')
        if shot:
            shutil.copyfile(HERE/'capture.addon32',game/'capture.addon32')
            env.update(OA_COMPARE_CAPTURE=d,F3_COMPARE_STEP='320',F3_COMPARE_BURST='1' if kind=='scout' else str(BURST),
                       F3_COMPARE_PRESENT='1')
        else:
            shutil.copyfile(release.BUILD/'tests/gpu.addon32',game/'gpu.addon32')
            env['F3_GPU_LOG']=str(out/'gpu.csv')
        inputs=[game/'rt_shaders/ArenaLighting.fx',game/'rt_shaders/dh_uber_rt.fx',game/MODES[mode],
                game/'openarena.exe',game/'opengl32.dll',*game.glob('*.addon32'),out/'sample.cfg',out/'ReShade.ini',Path(__file__)]
        info=dict(scene=scene,kind=kind,mode=mode,cmd=cmd,sha256={p.name:release.digest(p) for p in inputs})
        write(out/'inputs.json',info)
        startup=subprocess.STARTUPINFO()
        startup.dwFlags|=subprocess.STARTF_USESHOWWINDOW
        startup.wShowWindow=0
        proc=subprocess.Popen(cmd,cwd=game,env=env,startupinfo=startup)
        try:
            deadline=time.monotonic()+40
            while proc.poll() is None and time.monotonic()<deadline:
                viewport(proc.pid)
                time.sleep(.09)
            if proc.poll() is None: raise TimeoutError(out)
        finally:
            close(proc)
            for name in ('ReShade.log','profile/baseoa/qconsole.log','stderr.txt','states.csv'):
                if (game/name).is_file():shutil.copyfile(game/name,out/Path(name).name)
        log=(out/'ReShade.log').read_text(errors='replace')
        assert not proc.returncode and 'Failed to compile' not in log and '1280x720' in log
        frames,obs=read(out/'frames.csv'),read(out/'observed.csv')
        summary={'mode':mode,'scene':scene,'frames':len(frames),'renderer':re.findall(r'Running on (.+)',log)[-1],
                 'X3020':'X3020' in log}
        if shot:
            states={int(r[0]):list(map(float,r[1:])) for r in csv.reader((out/'states.csv').read_text().splitlines())}
            start=max(n for n in states if n%160==0)
            burst=1 if kind=='scout' else BURST
            for suffix in ('raw','present'):
                src=game/f'{start:05d}-{suffix}.ppm'
                Image.open(src).save(out/(suffix+'.png'),compress_level=2)
            summary.update(first=start,pose=pose(frames[start]),state=states[start],burst=burst)
            write(out/'result.json',summary)
            for n in range(start-60,start+burst):
                validate(frames,obs,mode,n)
                assert pose(frames[n])==summary['pose'], (n,pose(frames[n]),summary['pose'])
            if mode=='F4': assert states[start][:4]==[1]*4,states[start]
            if burst>1:
                def pixels(n,which):
                    return np.asarray(Image.open(game/f'{n:05d}-{which}.ppm'),dtype='int16')
                raw,lit=[np.stack([pixels(n,w) for n in range(start,start+burst)]) for w in ('raw','present')]
                still=(np.ptp(raw,axis=0)==0).all(axis=2)
                sigma=lit.astype('float32').std(axis=0).mean(axis=2)
                summary.update(still_frac=float(still.mean()),sigma=float(sigma[still].mean()),mean_abs=float(abs(lit[0]-raw[0]).mean()))
                np.savez_compressed(out/'stability.npz',sigma=sigma,still=still)
                assert (summary['mean_abs']==0)==(mode=='F2'),summary
        else:
            gpu=read(out/'gpu.csv')
            end=max(frames)-64
            start=end-COUNT+1
            ids=range(start,end+1)
            p=pose(frames[start])
            for n in ids:
                validate(frames,obs,mode,n)
                assert pose(frames[n])==p
            dt=[float(frames[n]['ms']) for n in ids]
            effects=[float(gpu[n]['gpu_ms']) for n in ids if n in gpu]
            assert len(effects)>=.98*COUNT and min(effects)>=0
            summary.update(first=start,last=end,pose=p,count=COUNT,ms=mean(dt),fps=1000/mean(dt),p95=sorted(dt)[int(.95*COUNT)-1],
                           gpu=median(effects),gpu_n=len(effects),duration_ms=sum(dt))
        write(out/'result.json',summary)
        print(out.relative_to(out.parents[2]), str(summary['pose']),summary.get('fps',summary.get('mean_abs')),flush=True)

if __name__=='__main__':
    ap=argparse.ArgumentParser()
    ap.add_argument('root',type=Path)
    ap.add_argument('kind',choices=['scout','capture','timing1','timing2'])
    ap.add_argument('scenes',nargs='+',choices=MAPS+list(ALT))
    ap.add_argument('--modes',nargs='+',choices=list(MODES),default=list(MODES))
    args=ap.parse_args()
    pin=release.verify(installed=True)
    print(pin['name'],pin['shader'],flush=True)
    for scene in args.scenes:
        for mode in (args.modes[::-1] if args.kind=='timing2' else args.modes):
            run(args.root.resolve()/args.kind/scene/mode,scene,mode,args.kind)
