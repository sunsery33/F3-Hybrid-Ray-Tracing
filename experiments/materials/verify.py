"""Recompute a material study directly from its compact paired evidence."""
import hashlib
import json
from pathlib import Path
import sys

import numpy as np
from PIL import Image

import study


def verify(output):
    protocol=json.loads((output/"protocol.json").read_text())
    results=json.loads((output/"metrics.json").read_text())
    assert list(results)==list(protocol["cases"])
    shader=output/"diagnostic.fx"
    shader_hash=hashlib.sha256(shader.read_bytes()).hexdigest()
    for key, expected in results.items():
        folder=output/key
        spec=json.loads((folder/"inputs.json").read_text())
        if spec["ArenaLighting.fx"]!=shader_hash:
            raise ValueError(f"Different diagnostic shader in {key}.")
        with np.load(folder/"evidence.npz",allow_pickle=False) as evidence:
            views=evidence["pairs"]
            frames=evidence["frames"].tolist()
        if frames!=study.selected(folder,key) or frames!=expected["frame_ids"]:
            raise ValueError(f"Missing or unexpected frame in {key}.")
        x0,y0,x1,y1=expected["rect"]
        assert [x0,y0,x1,y1]==list(study.CASES[key][1])
        for index,name in enumerate(("uniform","adapted","no-specular","terms")):
            with Image.open(folder/(name+".png")) as image:
                np.testing.assert_array_equal(np.asarray(image)[y0:y1,x0:x1],views[len(frames)//2,index])
        scores=study.summarize(views)
        for field,value in scores.items():
            np.testing.assert_allclose(value,expected[field],rtol=1e-6)
        print(key,len(frames),"frames verified",round(scores["retained_pct"],2),"% retained")
    return results


if __name__=="__main__":
    verify(Path(sys.argv[1]))
