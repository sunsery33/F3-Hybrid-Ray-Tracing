"""Audit raw captures and frame logs; make lossless comparison sheets and the offline viewer."""
from pathlib import Path
from statistics import mean,median
import argparse,csv,json
import numpy as np
from PIL import Image,ImageDraw,ImageFont
from measure import read,validate,pose,write,release,MODES
HERE=Path(__file__).resolve().parent
SCENES={
    'oa_rpg3dm2':('蓝灯大厅','看右上层的青色灯阵和下层白窗倒影。'),
    'oa_dm1':('红光石室','看左右红窗下方的地面，以及中央墙面的颜色。'),
    'blitzkrieg3':('工业厂房','看两侧的白灯、地面小道具和墙面接缝。'),
    'oa_thor':('霓虹平台','看横向灯带、平台边缘和暗色背景。'),
    'am_underworks2':('地下水道','看近处平台、立柱和下方的黄灯。'),
    'postal':('郊外棚屋','看棚屋内外的明暗过渡和沙土地面。F4 是自研无镜面预设，与 OpenArena 的 DH 分开比较。')}
LABELS=['原画','混合光追','DH Play','仅屏幕空间']
COLORS=['#cbd5df','#64e2cd','#efb575','#aeb9ff']
def obj(path):
    return json.loads(path.read_text(encoding='utf8'))
def capture_release(root):
    active=release.verify(installed=True)
    observed=obj(root/'capture/oa_rpg3dm2/F3/inputs.json')['sha256']['ArenaLighting.fx']
    if observed==active['shader']:
        return active
    archive=release.ROOT/'versions/openarena-v3.2.1'
    pin=obj(archive/'release.json')
    if observed!=pin['shader'] or observed!=release.digest(archive/'ArenaLighting.fx'):
        raise ValueError('No matching release for this capture')
    return pin
def array(path):
    a=np.array(Image.open(path)).astype(np.int16)
    assert a.shape==(720,1280,3)
    return a
def quality(root,scene):
    dirs={m:root/'capture'/scene/m for m in MODES}
    res={m:obj(p/'result.json') for m,p in dirs.items()}
    sig=res['F2']['state'][4:]
    raw={m:array(p/'raw.png') for m,p in dirs.items()}
    rgb={m:array(p/'present.png') for m,p in dirs.items()}
    baseline=rgb['F2']
    assert np.array_equal(baseline,raw['F2'])
    mask=np.ones((720,1280),dtype=bool)
    sigmas={}
    for m,p in dirs.items():
        r=res[m]
        assert r['mode']==m and r['scene']==scene and r['pose']==res['F2']['pose']
        assert r['first']==320 and r['burst']==8
        assert np.allclose(r['state'][4:],sig,rtol=0,atol=.00005),r['state']
        assert not (p/'gpu.csv').exists()
        assert obj(p/'inputs.json')['sha256']['ArenaLighting.fx']==capture_release(root)['shader']
        frames,obs=read(p/'frames.csv'),read(p/'observed.csv')
        states=list(csv.reader((p/'states.csv').read_text().splitlines()))
        assert len(states)==8
        for n,row in enumerate(states,320):
            assert int(row[0])==n and np.allclose(list(map(float,row[5:])),sig,rtol=0,atol=.00005)
            if m=='F4': assert list(map(float,row[1:5]))==[1]*4
            validate(frames,obs,m,n)
        with np.load(p/'stability.npz') as samples:
            mask &= samples['still'] & (raw[m]==baseline).all(axis=2)
            sigmas[m]=samples['sigma']
    assert mask.mean()>.35
    info={}
    for m in MODES:
        diff=abs(rgb[m]-baseline)[mask]
        colors=rgb[m][mask].astype('float32')
        y=.2126*colors[:,0]+.7152*colors[:,1]+.0722*colors[:,2]
        low,high=np.percentile(y,[5,95])
        info[m]=dict(delta=float(diff.mean()),changed=float((diff.max(axis=1)>=10).mean()*100),
                     luma=float(y.mean()),black=float(low),white=float(high),span=float(high-low),
                     sigma=float(sigmas[m][mask].mean()),raw_mae=float(abs(raw[m]-baseline).mean()),
                     image=(dirs[m]/'present.png').relative_to(root).as_posix(),
                     input=(dirs[m]/'raw.png').relative_to(root).as_posix())
    comp=abs(rgb['F3']-rgb['F7'])[mask]
    return dict(pose=res['F2']['pose'],axes_and_projection=sig,common=100*float(mask.mean()),
                f3_f7_delta=float(comp.mean()),f3_f7_over10=100*float((comp.max(axis=1)>=10).mean()),modes=info)

def measures(dt,gpu):
    return dict(fps=1000/mean(dt),ms=mean(dt),p95=sorted(dt)[int(np.ceil(.95*len(dt)))-1],
                gpu=median(gpu),frames=len(dt),samples=len(gpu))
def timed(root,scene,mode,reference,rounds):
    intervals,costs,parts=[],[],[]
    for i in range(1,rounds+1):
        out=root/f'timing{i}'/scene/mode
        r=obj(out/'result.json')
        assert r['mode']==mode and r['scene']==scene and r['pose']==reference
        hashes=obj(out/'inputs.json')['sha256']
        assert 'capture.addon32' not in hashes and hashes['ArenaLighting.fx']==capture_release(root)['shader']
        assert hashes['gpu.addon32']==release.digest(release.BUILD/'tests/gpu.addon32')
        assert not (out/'states.csv').exists()
        elapsed,gpu=[],[]
        frames,obs,queries=(read(out/f'{name}.csv') for name in ['frames','observed','gpu'])
        for n in range(r['first'],r['last']+1):
            validate(frames,obs,mode,n)
            assert pose(frames[n])==reference
            elapsed.append(float(frames[n]['ms']))
            if n in queries: gpu.append(float(queries[n]['gpu_ms']))
        assert len(elapsed)==640 and len(gpu)>=.98*len(elapsed)
        intervals.extend(elapsed)
        costs.extend(gpu)
        parts.append(measures(elapsed,gpu))
    return dict(**measures(intervals,costs),runs=parts)

def postal(root):
    d=root/'postal'
    x=obj(d/'summary.json')
    shot=x['capture']
    p=shot['pose_eye_forward_right_up_projection']
    modes={}
    for mode in MODES:
        t=x['timing'][mode]
        assert np.allclose(t['pose'],p[:3]+p[4:7],rtol=0,atol=.001)
        g,dt=t['gpu'],t['present']
        modes[mode]=dict(fps=dt['fps'],ms=dt['mean_ms'],p95=dt['p95_ms'],gpu=g['median_ms'],
                         frames=dt['samples'],samples=g['samples'],raw_mae=shot['raw_mae_vs_f2'][mode],
                         delta=shot['effect_mae'][mode],image=f'postal/{mode}.png',input=f'postal/{mode}-raw.png')
    return dict(pose=t['pose'],modes=modes)

def sheet(root,k,info,version):
    # Put text outside unmodified full-resolution pixel rectangles.
    w,h=1280,720
    gap=16
    sw,sh=2*w+3*gap,2*(h+80)+100+gap
    canvas=Image.new('RGB',(sw,sh),'#101923')
    d=ImageDraw.Draw(canvas)
    def text(x,y,s,size,color='#ecf3fa',bold=True,anchor='lm'):
        face=ImageFont.truetype('C:/Windows/Fonts/'+('msyhbd.ttc' if bold else 'msyh.ttc'),size)
        d.text((x,y),s,font=face,fill=color,anchor=anchor)
    game='POSTAL 2 Demo' if k=='postal' else 'OpenArena'
    text(22,45,game+'   /   '+SCENES[k][0]+'    '+('suburbs-demo' if k=='postal' else k),38)
    text(sw-22,48,version.replace('-',' ')+'     ·     RTX 5070 Ti     ·     1280 × 720     ·     同机位实测',28,'#a6bccb',False,'rm')
    for i,(m,r) in enumerate(info['modes'].items()):
        x=gap+i%2*(w+gap)
        y=100+i//2*(h+80)
        d.rectangle((x,y,x+w-1,y+79),fill='#1c2b3a')
        text(x+20,y+39,m+'   '+('无镜面' if m=='F4' and k=='postal' else LABELS[i]),34,COLORS[i])
        text(x+w-18,y+39,f"{r['fps']:.1f} FPS      P95  {r['p95']:.2f} ms      特效 GPU  {r['gpu']:.3f} ms",26,'#e6eff7',False,'rm')
        with Image.open(root/r['image']) as image:
            canvas.paste(image,(x,y+80))
    canvas.save(root/f'{k}.png',compress_level=4)
    canvas.resize((sw//2,sh//2),Image.Resampling.LANCZOS).save(root/f'{k}-preview.png')
def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('root',type=Path)
    ap.add_argument('--rounds',type=int,default=2)
    ap.add_argument('--quality-only',action='store_true')
    args=ap.parse_args()
    root=args.root.resolve()
    pin=capture_release(root)
    scenes={}
    for k in list(SCENES)[:-1]:
        if args.quality_only and not (root/'capture'/k/'F7/stability.npz').exists(): continue
        q=quality(root,k)
        print(k, 'mask %.3f'%q['common'],'MAE F3/F7 %.4f'%q['f3_f7_delta'],[(m,round(t['delta'],3),round(t['sigma'],3),round(t['raw_mae'],3)) for m,t in q['modes'].items()])
        if not args.quality_only:
            for m,t in q['modes'].items(): t.update(timed(root,k,m,q['pose'],args.rounds))
        scenes[k]=q
    if args.quality_only:return
    summary={}
    for m in MODES:
        group=[r['modes'][m] for r in scenes.values()]
        s={key:mean(t[key] for t in group) for key in ('ms','p95','gpu','sigma','delta','changed','luma','black','white','span')}
        s['fps']=1000/s['ms']
        s['frames']=sum(t['frames'] for t in group)
        s['samples']=sum(t['samples'] for t in group)
        summary[m]=s
    if (root/'postal/summary.json').is_file():scenes['postal']=postal(root)
    flat=[]
    for k,q in scenes.items():
        q['title'],q['note']=SCENES[k]
        sheet(root,k,q,pin['name'])
        for m,t in q['modes'].items():
            flat.append(dict(scene=k,title=q['title'],mode=m,
                **{x:t.get(x) for x in 'fps ms p95 gpu frames samples luma black white span sigma delta changed raw_mae image input'.split()},
                static_identical_pct=q.get('common'),f3_vs_f7_mae=q.get('f3_f7_delta')))
    with (root/'metrics.csv').open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=list(flat[0]))
        w.writeheader()
        w.writerows(flat)
    panel=obj(root/'panel/panel.json')
    assert panel['verified_modes_and_samples'] and panel['shader_sha256']['new']==pin['shader']
    assert release.digest(root/'panel/panel.png')==panel['figure_sha256']
    result=dict(version=pin['name'],shader=pin['shader'],rounds=args.rounds,scenes=scenes,pooled=summary,
                signals=panel['windows'],
                panel=panel['run'],hardware=obj(root/'capture/oa_rpg3dm2/F3/result.json')['renderer'])
    write(root/'summary.json',result)
    content=(HERE/'viewer.html').read_text(encoding='utf8').replace('/*DATA*/',json.dumps(result,ensure_ascii=False,allow_nan=False))
    content=content.replace('v3.2.1',pin['name'].removeprefix('F3-'))
    (root/'index.html').write_text(content,encoding='utf8')
    print(json.dumps(summary,indent=2))
if __name__=='__main__':main()
