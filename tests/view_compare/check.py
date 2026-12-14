"""Cross-check the packaged images, measurements, local links, and pinned release."""
from pathlib import Path
from html.parser import HTMLParser
from statistics import mean
import csv,sys,subprocess,json
import numpy as np
from PIL import Image
from summary import obj,capture_release
class Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.targets=[]
        self.ids=[]
    def handle_starttag(self,tag,attrs):
        fields=dict(attrs)
        if 'id' in fields:self.ids.append(fields['id'])
        for k in ('src','href'):
            if k in fields:self.targets.append(fields[k])

def check(root):
    r=obj(root/'summary.json')
    assert r['shader']==capture_release(root)['shader']
    html=(root/'index.html').read_text(encoding='utf8')
    links=Links()
    links.feed(html)
    assert len(links.ids)==len(set(links.ids))
    for t in links.targets:
        if t.startswith('#'):assert t[1:] in links.ids
        else:assert (root/t).is_file()
    assert (root.parent/r['panel']/'panel/metrics.json').is_file()
    with (root/'metrics.csv').open(encoding='utf-8-sig') as f:
        flat=list(csv.DictReader(f))
    assert len(flat)==len(r['scenes'])*4
    for k,p in r['scenes'].items():
        sheet=np.asarray(Image.open(root/(k+'.png')))
        assert sheet.shape==(1716,2608,3)
        assert (root/(k+'-preview.png')).is_file()
        for i,(m,t) in enumerate(p['modes'].items()):
            x,y=16+i%2*1296,180+i//2*800
            source=Image.open(root/t['image'])
            assert np.array_equal(np.asarray(source),sheet[y:y+720,x:x+1280])
            assert (root/t['input']).is_file()
            assert any(v['scene']==k and v['mode']==m and float(v['fps'])==t['fps'] for v in flat)
            assert abs(t['ms']*t['fps']-1000)<.0001
            assert t['samples']>=t['frames']*.98
            if k!='postal':
                assert t['frames']==1280 and len(t['runs'])==2
                assert abs(mean(z['ms'] for z in t['runs'])-t['ms'])<1.e-6
            else:
                for phase in ('timing','capture'):
                    state=obj(root/k/phase/'status.json')
                    assert state['exit']==0 and state['gl_errors']==0 and state['player_verified_before_sample']
    # Smoke-test the self-contained JavaScript against a small local DOM fixture.
    js=html.partition('<script>')[2].partition('</script>')[0]
    stub="""const assert=require('assert'), fs=require('fs');
const el=()=>({value:'',children:[],append(e){this.children.push(e)},style:{setProperty(k,v){this[k]=v}},setAttribute(k,v){this[k]=v}});
const nodes=Object.fromEntries(IDS.map(n=>[n,el()]));
const document={getElementById:id=>nodes[id],createElement:el};
""".replace('IDS',json.dumps(links.ids))
    tests="""
for(const b of $('scenes').children){
 b.onclick();
 for(const m of modes){
   $('L').value=m;$('L').onchange();
   assert(fs.existsSync($('imgL').src));assert(fs.existsSync($('imgR').src));
   assert($('values').innerHTML.includes(name(m)));
 }
 $('hybrid').onclick();$('swap').onclick();
 assert.equal($('L').value,'F7');assert.equal($('R').value,'F3');
 $('show').onclick();assert(!$('plate').hidden);
 assert(fs.existsSync($('plate').href));$('show').onclick();
 $('split').value=27;$('split').oninput();assert.equal($('compare').style['--split'],'27%');
}
assert(fs.existsSync($('lampdata').href));
console.log('Viewer passed',keys.length,'scenes');"""
    subprocess.run(['node','-'],input=(stub+js+tests).encode('utf8'),cwd=root,check=True)
    print('Verified',len(flat),'unaltered 1280x720 images and',sum(t['frames'] for t in r['pooled'].values()),'OpenArena timing frames.')
if __name__=='__main__':
    check(Path(sys.argv[1]).resolve())
