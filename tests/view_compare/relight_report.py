"""Verify the F3 contrast revision against the fixed-view dataset. No game launches."""
import csv,json,os,sys
from pathlib import Path
from statistics import mean
from PIL import Image,ImageDraw,ImageFont
import numpy as np
from relight import MAPS,release
from summary import obj,SCENES

OUT=release.ROOT/'results/20261212-lighting-v33'
OLD=OUT.parent/'20261212-four-modes'
NEW=OUT/'b'
OLD_PANEL=OUT.parent/'20261212-P2/pairs-01'
PRIOR=release.digest(release.ROOT/'versions/openarena-v3.2.1/ArenaLighting.fx')
REV=release.digest(NEW/'ArenaLighting.fx')
def href(p):
    return Path(os.path.relpath(p,OUT)).as_posix()
def paths(scene):
    if scene=='postal':
        cap=obj(NEW/'postal/capture/metrics.json')
        for d,h in ((OLD,PRIOR),(NEW,REV)):
            assert obj(d/'postal/capture/inputs.json')['hashes']['ArenaLighting.fx']==h
            assert obj(d/'postal/capture/metrics.json')['pose_eye_forward_right_up_projection']==cap['pose_eye_forward_right_up_projection']
            status=obj(d/'postal/capture/status.json')
            assert not status['gl_errors'] and status['player_verified_before_sample']
        for m,d in [('old',OLD),('new',NEW),('base',NEW)]:
            n='F2' if m=='base' else 'F3'
            yield m,d/f'postal/{n}.png',d/f'postal/{n}-raw.png',None
    else:
        reference=obj(OLD/'capture'/scene/'F2/result.json')
        for m,d,r in [('old',OLD,'F3'),('new',NEW,'F3'),('dh',OLD,'F4'),('base',OLD,'F2')]:
            f=d/'capture'/scene/r
            info=obj(f/'result.json')
            hashes=obj(f/'inputs.json')['sha256']
            assert hashes['ArenaLighting.fx']==(REV if d==NEW else PRIOR)
            if r=='F4':
                assert info['state'][:4]==[1]*4
                assert hashes['dh_uber_rt.fx']==release.digest(release.OA/'Play/rt_shaders/dh_uber_rt.fx')
            assert info['pose']==reference['pose'] and info['state'][4:]==reference['state'][4:]
            assert info['first']==320 and info['burst']==8
            yield m,f/'present.png',f/'raw.png',f/'stability.npz'
def y(a):
    return a[...,0]*.2126+a[...,1]*.7152+a[...,2]*.0722
def score(scene):
    sources=list(paths(scene))
    mask=np.ones((720,1280),bool)
    ref=np.asarray(Image.open(sources[-1][2]))
    for m,path,raw,stability in sources:
        mask&=(ref==np.asarray(Image.open(raw))).all(2)
        if stability:
            with np.load(stability) as file:mask&=file['still']
    dark=(y(ref)<20)&mask
    assert mask.mean()>.5 and dark.sum()>1000
    out=dict(name=SCENES[scene][0],static_pct=100*float(mask.mean()),dark_pixels=int(dark.sum()),modes={})
    for m,path,raw,stability in sources:
        a=np.asarray(Image.open(path))
        v=y(a); lo,hi=np.percentile(v[mask],[5,95])
        d=dict(source=href(path),sha256=release.digest(path),shadow=float(v[dark].mean()),
               mean=float(v[mask].mean()),span=float(hi-lo),clip_pct=100*float((a[mask].max(1)==255).mean()))
        if stability:
            with np.load(stability) as file:d['sigma']=float(file['sigma'][mask].mean())
        out['modes'][m]=d
    return out
def sheet(scenes,keys,name,w):
    h=w*9//16
    step=h+64
    img=Image.new('RGB',(w*3+40,len(keys)*step+80),'#101921')
    draw=ImageDraw.Draw(img)
    def label(x,y,s,size,c='#ecf2f8',bold=False,right=False):
        font=ImageFont.truetype('C:/Windows/Fonts/'+('msyhbd.ttc' if bold else 'msyh.ttc'),size)
        draw.text((x,y),s,font=font,fill=c,anchor='rm' if right else 'lm')
    label(12,35,'F3    /    光照合成调整',30,bold=True)
    label(img.width-12,35,'同机位实机截图     ·     1280 × 720     ·     暗部均值按原画亮度低于 20 的区域统计',20,'#a1b8c8',right=True)
    names=dict(old='旧版 F3',new='新版 F3',dh='DH Play',base='原画 F2')
    for j,k in enumerate(keys):
        q=scenes[k]
        for i,(m,d) in enumerate(list(q['modes'].items())[:3]):
            x=10+(10+w)*i
            top=70+step*j
            draw.rectangle((x,top,x+w-1,top+53),fill='#1a303a' if m=='new' else '#1a2935')
            label(x+12,top+26,names[m]+'    /    '+q['name'],23,'#73e6c6' if m=='new' else '#e0e7ef',True)
            label(x+w-12,top+26,'暗部均值  %.1f'%d['shadow'],21,'#c3d4de',right=True)
            with Image.open(OUT/d['source']) as pic:
                img.paste(pic if w==1280 else pic.resize((w,h),Image.Resampling.LANCZOS),(x,top+54))
    img.save(OUT/name,compress_level=3)
def main():
    scenes={k:score(k) for k in MAPS+['postal']}
    for k,q in scenes.items():
        print(k,[(m,round(d['shadow'],2),round(d['mean'],1),round(d['span'],1)) for m,d in q['modes'].items()])
        if k=='postal':
            assert obj(NEW/'postal/timing/inputs.json')['hashes']['ArenaLighting.fx']==REV
            assert obj(NEW/'postal/timing/status.json')['gl_errors']==0
            perf=obj(NEW/'postal/timing/metrics.json')['F3']
            q.update(fps=perf['present']['fps'],gpu=perf['gpu']['median_ms'])
        else:
            perf=NEW/'timing1'/k/'F3'
            t=obj(perf/'result.json')
            hashes=obj(perf/'inputs.json')['sha256']
            assert hashes['ArenaLighting.fx']==REV and 'capture.addon32' not in hashes
            assert t['pose']==obj(NEW/'capture'/k/'F3/result.json')['pose'] and t['gpu_n']==t['count']==640
            q.update(fps=t['fps'],gpu=t['gpu'])
        sheet(scenes,[k],k+'.png',1280)
    sheet(scenes,MAPS[:2],'preview.png',608)
    pooled={}
    for m in ('base','old','new','dh'):
        groups=[scenes[k] for k in MAPS]
        def average(key):
            return mean(g['modes'][m][key] for g in groups)
        pooled[m]=dict(shadow=sum(g['dark_pixels']*g['modes'][m]['shadow'] for g in groups)/sum(g['dark_pixels'] for g in groups),
                       mean=average('mean'),span=average('span'),sigma=average('sigma'),clip_pct=average('clip_pct'))
    panel={}
    for key,root,sha in [('old',OLD_PANEL,PRIOR),('new',NEW/'panel',REV)]:
        record=obj(root/'metrics.json')
        assert record['sha256']['new']==record['sha256']['f7']==sha
        panel[key]=record['windows']
        assert record['windows']['early']['new']['coverage']>.95
        assert record['windows']['middle']['new']['coverage']>.95
        assert record['windows']['expired']['new']['detected_pixels']==0
        assert all(record['windows'][w]['f7']['detected_pixels']==0 for w in ('early','middle','expired'))
    print('Pooled',pooled)
    result=dict(old=PRIOR,new=REV,scenes=scenes,pooled=pooled,panel=panel)
    (OUT/'lighting.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf8')
    rows=[dict(scene=k,mode=m,**d) for k,q in scenes.items() for m,d in q['modes'].items()]
    with (OUT/'lighting.csv').open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
    html=Path(__file__).with_name('relight.html').read_text(encoding='utf8')
    (OUT/'index.html').write_text(html.replace('/*DATA*/',json.dumps(result,ensure_ascii=False)),encoding='utf8')
if __name__=='__main__':main()
