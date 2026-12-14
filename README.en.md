# F3 · Hybrid Ray Tracing for Classic Games

[中文首页](README.md) · [Shader](core/ArenaLighting.fx) · [Camera adapters](runtime) · [Offline checks](tools/verify_offline.py) · [Data notes](evidence/README.md)

Can a lamp that just left the screen still appear in the reflection on a newly visible floor? F3 reconstructs visible surfaces from the game’s color, depth and camera matrices. Diffuse and glossy rays test screen depth first. Rays that miss can intersect local planes stored in a short-lived, camera-centered world grid.

![V3.1 voxel lookup, V3.2 plane intersection and screen-only control](evidence/panel/comparison.png)

In this controlled OpenArena replay, the early off-screen reflection overlaps the geometric reference with an IoU of 0.224 for V3.1 and 0.844 for V3.2. The screen-only control has no detections at the two-level threshold. The reference measures geometric placement in this room. It does not establish general photometric accuracy.

## Recompute the archived results

Use Python 3.11 in a virtual environment from the root of this repository.

```sh
python -m pip install -r requirements.txt
python tools/verify_offline.py
```

The script checks the lamp response maps, paired denoising samples, gameplay frame intervals and pooled brightness statistics. A successful run ends in `PASS`. No game installation, GPU or network connection is required after installing dependencies.

## Reading order

1. [Decode the camera](runtime/shared/camera.hpp) and [capture the scene](runtime/shared/runtime.hpp).
2. [Reconstruct surfaces](core/ArenaLighting.fx#L86-L133), [update the grid](core/ArenaLighting.fx#L273-L337) and [intersect cached planes](core/ArenaLighting.fx#L339-L377).
3. [Trace and reuse history](core/ArenaLighting.fx#L543-L637), then [filter and composite](core/ArenaLighting.fx#L643-L698).
4. [Inspect the measurement code](experiments/openarena/measurement.py) and [interpret the ablation](evidence/denoise/metrics.json).

The source snapshot is V3.3.0. The 61-second gameplay measurements were recorded with V3.2.1 on an RTX 5070 Ti at 1280 × 720. V3.3.0 has separate short tests. The Windows capture tools depend on external game installations and libraries omitted here. See the [project overview and acknowledgements](README.md) for details.
