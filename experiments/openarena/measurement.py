"""Geometry and four-condition measurements for the OpenArena V3 panel room."""
import csv
import json
from functools import lru_cache

import numpy as np
from PIL import Image


RANGES = {"early": (12, 60), "middle": (84, 126), "expired": (186, 234)}
STAGES = (*RANGES, "visible")
WIDTH, HEIGHT = 640, 360
ROW, COL = np.mgrid[:HEIGHT, :WIDTH]
# The capture add-on reads the top-left pixel of each 2x2 block.
NDC_X = (2 * COL + .5) / WIDTH - 1
NDC_Y = 1 - (2 * ROW + .5) / HEIGHT

# The original V3 calibration used the middle frames of the downward and
# horizontal views. Retain those exact transforms even if frame numbers drift.
# Rows are eye, right, up, forward. Projection uses the two focal scale factors.
DOWN = np.array([
    [-1.1920929e-7, 0., 50.125],
    [0., -1., 0.],
    [.99932235, 0., .036807284],
    [.036807284, 0., -.99932235],
])
VISIBLE = np.array([
    [-380.83081, 0., 50.125004],
    [0., -1., 0.],
    [0., 0., 1.],
    [1., 0., 0.],
])
FOCAL = np.array([.70020753, 1.2448133])


def safe_divisor(values):
    return np.where(np.abs(values) < 1.e-9, 1.e-9, values)


@lru_cache(maxsize=2)
def geometry(horizontal):
    """Project the panel at x=84 onto the z=0 mirror in the calibration map."""
    eye, right, up, forward = VISIBLE if horizontal else DOWN
    direction = forward + NDC_X[..., None] * right / FOCAL[0] + NDC_Y[..., None] * up / FOCAL[1]
    distance = -eye[2] / safe_divisor(direction[:, :, 2])
    world = eye + direction * distance[..., None]
    floor = ((distance > 4) & (np.abs(world[:, :, 0]) < 767)
             & (np.abs(world[:, :, 1]) < 383) & (ROW >= 48))
    t = (84 - world[:, :, 0]) / safe_divisor(direction[:, :, 0])
    y = world[:, :, 1] + direction[:, :, 1] * t
    z = -direction[:, :, 2] * t
    truth = floor & (t > 0) & (np.abs(y) <= 42) & (z >= 154) & (z <= 306)
    near = floor & (t > 0) & (np.abs(y) < 84) & (z > 78) & (z < 382) & ~truth
    return world, floor, truth, near


def camera(row):
    return row[1:17].reshape(4, 4)[:, :3]


def project(row, points):
    eye, right, up, forward = camera(row)
    relative = points - eye
    z = relative @ forward
    divisor = np.where(np.abs(z) > 1.e-6, z, 1.)
    u = (.5 + .5 * row[17] * (relative @ right) / divisor) * WIDTH - .25
    v = (.5 - .5 * row[18] * (relative @ up) / divisor) * HEIGHT - .25
    valid = (u >= 0) & (u < WIDTH-1) & (v >= 0) & (v < HEIGHT-1) & (z > 4)
    return u, v, valid


def align(image, row, horizontal):
    reference = VISIBLE if horizontal else DOWN
    if (np.max(np.abs(camera(row) - reference)) < .001
            and np.max(np.abs(row[17:19] - FOCAL)) < .00001):
        return image
    world, _, truth, _ = geometry(horizontal)
    u, v, valid = project(row, world)
    if not valid[truth].all():
        raise ValueError("The projected mirror region is outside the recorded view.")
    u = np.clip(u, 0, WIDTH-1.01)
    v = np.clip(v, 0, HEIGHT-1.01)
    x, y = u.astype(int), v.astype(int)
    dx, dy = u-x, v-y
    upper = (1-dx)*image[y, x] + dx*image[y, x+1]
    lower = (1-dx)*image[y+1, x] + dx*image[y+1, x+1]
    return np.where(valid, (1-dy)*upper + dy*lower, 0).astype("f4")


def red(image):
    return image[:, :, 0] - image[:, :, 1]


def pixels(folder, row, stage):
    with Image.open(folder / f"{int(row[0]):05d}-{stage}.ppm") as frame:
        if frame.size != (WIDTH, HEIGHT):
            raise ValueError(f"Unexpected capture size: {frame.size}")
        return np.array(frame, dtype=np.int16)


def groups(rows, frames):
    tilt = next((i for i, frame in frames.items()
                 if int(frame["world_draws"]) and float(frame["forward_z"]) < -.998), None)
    if tilt is None:
        raise ValueError("No downward turn in frame log.")
    result = {"warm": rows[(rows[:, 0] < tilt) & (rows[:, 15] > .998)]}
    offset = rows[:, 0] - tilt
    for stage, (lo, hi) in RANGES.items():
        result[stage] = rows[(offset >= lo) & (offset <= hi) & (rows[:, 15] < -.998)]
    result["visible"] = rows[(rows[:, 0] > rows[-1, 0] - 60)
                             & (abs(rows[:, 15]) < .01) & (rows[:, 1] < -250)]
    return tilt, result


def check_state(row, frame, state, mode, specular):
    dh = mode == "dh"
    if (state[:2] != (int(dh), int(not dh)) or int(frame["applied"]) != int(not dh)
            or int(frame["world_draws"]) < 1 or int(frame["view"])
            or int(frame["screen_only"]) != int(mode == "f7")):
        raise ValueError(f"Frame {int(row[0])} does not match the requested mode {mode}.")
    if dh:
        if state[2] != specular or row[25] != specular:
            raise ValueError("DH bSSR differs from the requested reflection setting.")
    elif abs(row[26] - (.65 if specular else 0.)) > .0001:
        raise ValueError(f"Unexpected F3 reflection amount: {row[26]}")


def analyze(folder, mode, lamp, specular, output):
    rows = np.loadtxt(folder / "poses.csv", delimiter=",", ndmin=2)
    if rows.shape[1] != 27 or not np.isfinite(rows).all():
        raise ValueError("Invalid capture pose log.")
    rows = rows[rows[:, 21] > .5]
    if not len(rows):
        raise ValueError("No valid camera poses.")
    with (folder / "frames.csv").open() as stream:
        frames = {int(row["frame"]): row for row in csv.DictReader(stream)}
    with (folder / "states.csv").open() as stream:
        states = {int(row[0]): tuple(map(int, row[1:4])) for row in csv.reader(stream)}
    tilt, sampled = groups(rows, frames)
    with (folder / "clock.csv").open() as stream:
        clock = {int(r["frame"]): r for r in csv.DictReader(stream)}
    elapsed = np.cumsum([float(frames[n]["ms"])*.001 for n in range(max(frames)+1)])
    record = {}
    maps = {}
    for stage, chosen in sampled.items():
        if len(chosen) < 4:
            raise ValueError(f"Insufficient {stage} samples: {len(chosen)}")
        samples = []
        for row in chosen:
            index = int(row[0])
            check_state(row, frames[index], states[index], mode, specular)
            background = red(pixels(folder, row, "raw"))
            if lamp == "on":
                count = np.count_nonzero(background > 64)
                if (stage in RANGES and count) or (stage not in RANGES and count <= 500):
                    raise ValueError(f"Lamp visibility check failed for {stage}, frame {index}.")
            if stage != "warm":
                change = (red(pixels(folder, row, "lit")) - background).astype("f4")
                samples.append(align(change, row, stage == "visible"))
        if samples:
            maps[stage] = np.mean(samples, axis=0).astype("f4")
        mid = chosen[len(chosen)//2]
        record[stage] = {"frame": int(mid[0]), "count": len(chosen),
                         "observed_gain": float(mid[26]), "dh_ssr": bool(mid[25]),
                         "sample_frames": chosen[:, 0].astype(int).tolist(),
                         "pose": mid[[1, 2, 3, 13, 14, 15]].tolist()}
        if stage in RANGES:
            seconds = elapsed[chosen[:,0].astype(int)] - elapsed[tilt]
            record[stage]["seconds_since_tilt"] = [float(seconds[0]),float(seconds[-1])]
            if mode=="new" and stage=="expired" and seconds[0]<float(clock[tilt]["lifetime_seconds"]):
                raise ValueError("Expiry samples were taken before the time-based cache expired.")
        if lamp == "on" and specular and stage != "middle":
            for source in ("raw", "lit"):
                image = Image.fromarray(pixels(folder, mid, source).astype(np.uint8))
                image.save(output / f"{mode}-{stage}-{source}.png")
    if lamp == "on" and specular:
        world, _, truth, _ = geometry(False)
        ground = world[truth]
        for row in rows[rows[:, 0] < tilt]:
            if np.any(red(pixels(folder, row, "raw")) > 64) and project(row, ground)[2].any():
                raise ValueError("The target ground was visible while observing the lamp.")
    stem = f"{mode}_{lamp}_{int(specular)}"
    np.savez_compressed(output / (stem + ".npz"), **maps)
    (output / (stem + ".json")).write_text(json.dumps(record, indent=2), encoding="utf-8")


def score(samples, mode, stage):
    """Difference in differences removes the diffuse response to the panel."""
    images = {}
    for lamp in ("on", "off"):
        for specular in (0, 1):
            with np.load(samples / f"{mode}_{lamp}_{specular}.npz") as archive:
                images[lamp, specular] = archive[stage]
    total = images["on", 1] - images["off", 1]
    matte = images["on", 0] - images["off", 0]
    signal = total - matte
    _, floor, truth, near = geometry(stage == "visible")
    prediction = (signal >= 2) & floor
    result = {"inside_red": float(signal[truth].mean()), "coverage": float(prediction[truth].mean()),
              "iou": float((prediction & truth).sum() / (prediction | truth).sum()),
              "outside_near_red": float(signal[near].mean()),
              "total_red_including_diffuse": float(total[truth].mean()),
              "non_specular_red": float(matte[truth].mean()),
              "target_pixels": int(truth.sum()), "detected_pixels": int(prediction.sum())}
    return result, signal, truth
