"""Run an isolated shader candidate through the existing release probes."""
import argparse
from pathlib import Path
import sys
from unittest.mock import patch
import measure
from measure import release
from experiments import smoke
MAPS=['oa_rpg3dm2','blitzkrieg3','oa_dm1','oa_thor','am_underworks2']
def main():
    p=argparse.ArgumentParser()
    p.add_argument('folder',type=Path)
    p.add_argument('test',choices=['capture','panel','timing1','postal','postal-all'])
    p.add_argument('maps',nargs='*')
    args=p.parse_args()
    d=args.folder.resolve()
    shader=d/'ArenaLighting.fx'
    assert shader.is_file()
    print('Testing',shader,release.digest(shader),flush=True)
    release.verify(installed=True)
    with patch.object(smoke,'CORE',shader):
        if args.test=='panel':
            sys.path.insert(0,str(release.ROOT/'experiments/surface'))
            import paired
            room=paired.room
            room.CORE=shader
            room.SHADERS.update(new=shader,f7=shader)
            room.LABELS.update(new='F3 3.3 candidate')
            sys.argv=['paired.py','--output',str(d/'panel'),'--modes','new','f7']
            paired.main()
        elif args.test.startswith('postal'):
            import postal
            sys.argv=['postal.py',str(d/'postal'),'--focused','--phase','all' if args.test=='postal-all' else 'capture']
            postal.main()
        else:
            for scene in (args.maps or MAPS):
                if scene not in MAPS: raise ValueError(scene)
                measure.run(d/args.test/scene/'F3',scene,'F3',args.test)
if __name__=='__main__':main()
