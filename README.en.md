# F3 · Hybrid Ray Tracing for Classic Games

[中文首页](README.md) · [Shader](core/ArenaLighting.fx) · [Camera adapters](runtime) · [Offline checks](tools/verify_offline.py) · [Data notes](evidence/README.md)

Can a lamp that just left the screen still appear in the reflection on a newly visible floor? F3 reconstructs visible surfaces from the game’s color, depth and camera matrices. Diffuse and glossy rays test screen depth first. Rays that miss can intersect local planes stored in a short-lived, camera-centered world grid.

## Four speakers, 12 minutes

Each speaker has three minutes, including playback. The [timed outline](presentation/Outline.md) and [20 practice questions](presentation/Questions-and-Answers.md) are in Chinese. The classroom presentation uses offline video and stills. The two clips below are planned recordings.

| Time | Speaker and study guide | What to show |
|---|---|---|
| 0:00–3:00 | [A · Bringing Ray Tracing to Classic Games](docs/01-Geometry.md) | Open with a 40-second comparison, then explain what screen-space reflections miss. |
| 3:00–6:00 | [B · Hybrid Ray Tracing and Surface Cache](docs/02-Hybrid.md) | Compare entering a voxel with hitting the surface inside it. Check the reflected lamp against its reference outline. |
| 6:00–9:00 | [C · Denoising and Visual Enhancement](docs/03-Denoising.md) | Explain flicker, motion trails and the difference between reflections on metal and dirt. |
| 9:00–12:00 | [D · Real-world Demonstration and Evaluation](docs/04-Evaluation.md) | Play 70 seconds of footage from both games, then discuss image quality, performance and limitations. |

## Lamp experiment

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
