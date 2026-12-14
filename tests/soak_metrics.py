"""Read-only acceptance metrics for a continuous 60 s F3 gameplay window.

Frame IDs are inclusive. A row's ms is the presentation interval ending at
that frame. No startup trimming, outlier rejection or reconstruction of gaps.
Camera lengths are in the game's coordinate units, not metres.
"""
import argparse
from collections import Counter
import csv
import json
import math
from pathlib import Path
import re
from statistics import median


_POSE = ("eye_x", "eye_y", "eye_z", "forward_x", "forward_y", "forward_z")
_FLAGS = ("pre_hud", "applied", "screen_only", "view")
_FIELDS = ("frame", "ms", "perspective_draws", "world_draws", *_POSE, *_FLAGS)
_MIN_MS = 60000
_JUMP = 160.0  # Same threshold as History::update in runtime/shared/camera.hpp.
_WINDOW_MS = 10000


def _read(folder, start, end):
    rows, seen = [], set()
    counts = dict(duplicates=0, out_of_order=0, malformed=0, bad_interval=0, bad_camera=0)
    with (folder/"frames.csv").open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        if not reader.fieldnames or not set(_FIELDS).issubset(reader.fieldnames):
            raise ValueError("Missing columns in frames.csv")
        last = start-1
        for raw in reader:
            try:
                n = int(raw["frame"])
                if not start <= n <= end:
                    continue
                counts["out_of_order"] += n < last
                last = n
                if n in seen:
                    counts["duplicates"] += 1
                    continue
                seen.add(n)
                dt = float(raw["ms"])
                pose = tuple(float(raw[k]) for k in _POSE)
                perspective, world = int(raw["perspective_draws"]), int(raw["world_draws"])
                flags = tuple(int(raw[k]) for k in _FLAGS)
                if None in raw or any(v not in (0,1) for v in flags[:3]) or not 0 <= flags[3] <= 4:
                    raise ValueError("Unexpected flag or excess columns.")
            except (ValueError, TypeError):
                counts["malformed"] += 1
                continue
            if not math.isfinite(dt) or dt <= 0:
                counts["bad_interval"] += 1
                continue
            valid = (0 < world <= perspective and all(math.isfinite(x) for x in pose)
                     and abs(math.hypot(*pose[3:])-1) < .025)
            counts["bad_camera"] += not valid
            rows.append((n,dt,pose if valid else None,flags))
    expected = end-start+1
    counts.update(start=start,end=end,expected=expected,frames=len(rows),missing=expected-len(seen))
    counts["complete"] = (len(rows)==expected and not any(
        counts[k] for k in ("duplicates","out_of_order","malformed","bad_interval","missing")))
    return rows,counts


def _timing(rows):
    ms = sorted(row[1] for row in rows)
    n = len(ms)
    total = math.fsum(ms)
    return dict(samples=n, seconds=total/1000, fps=1000*n/total if n else None,
                p50_ms=median(ms) if n else None,
                p95_ms=ms[math.ceil(.95*n)-1] if n else None,
                p99_ms=ms[math.ceil(.99*n)-1] if n else None,
                max_ms=ms[-1] if n else None,
                slowest_frame=max(rows,key=lambda row:row[1])[0] if n else None,
                over_33_3ms=sum(x>33.3 for x in ms),over_50ms=sum(x>50 for x in ms),
                over_100ms=sum(x>100 for x in ms))


def _motion(rows):
    elapsed = distance = continuous = xy = largest = biggest_turn = 0.
    jumps = 0
    largest_at = None
    prior = prior_yaw = None
    pitches, yaws = [], []
    windows = [[] for _ in range(6)]
    for n,dt,pose,_ in rows:
        elapsed += dt
        if pose is None:
            prior = prior_yaw = None
            continue
        eye,forward = pose[:3],pose[3:]
        x,y,z = forward
        pitches.append(math.degrees(math.atan2(z,math.hypot(x,y))))
        # Unwrap yaw at +/-180. Near a vertical pole, yaw is undefined.
        if math.hypot(x,y) > .0001:
            heading = math.degrees(math.atan2(y,x))
            if prior_yaw is not None:
                heading = prior_yaw + (heading-prior_yaw+180)%360-180
            yaws.append(heading)
            prior_yaw = heading
        if prior is not None and prior[0]+1 == n:
            _,old,unit = prior
            step = math.dist(old,eye)
            distance += step
            if step > largest:
                largest,largest_at = step,n
            if step >= _JUMP:
                jumps += 1
            else:
                continuous += step
                xy += math.dist(old[:2],eye[:2])
            dot = sum(a*b for a,b in zip(unit,forward))/(math.hypot(*unit)*math.hypot(*forward))
            biggest_turn = max(biggest_turn,math.degrees(math.acos(max(-1.,min(1.,dot)))))
        prior = (n,eye,forward)
        index = math.ceil(elapsed/_WINDOW_MS)-1
        if index < len(windows):
            windows[index].append((n,eye))
    detail = []
    for i,points in enumerate(windows):
        # Require actual horizontal travel, not a view turn or idle vertical bob.
        # Discontinuities at respawn must not by themselves satisfy a window.
        anchor = previous = None
        radius = 0.
        for n,eye in points:
            if previous is None or previous[0]+1 != n or math.dist(previous[1],eye) >= _JUMP:
                anchor = eye
            radius = max(radius,math.dist(anchor[:2],eye[:2]))
            previous = n,eye
        detail.append(dict(start_s=10*i,end_s=10*(i+1),samples=len(points),
                           max_xy_excursion=radius,moved=radius>=1.0))
    return dict(distance=distance,continuous_distance=continuous,continuous_xy_distance=xy,
                max_step=largest,max_step_frame=largest_at,steps_ge_160=jumps,
                max_turn_deg=biggest_turn,pitch_span_deg=max(pitches)-min(pitches) if pitches else None,
                yaw_span_deg=max(yaws)-min(yaws) if yaws else None,
                windows=detail,all_windows_moved=all(w["moved"] for w in detail))


def _mode(folder,rows):
    # POSTAL 2 matte also sets applied=1. Only the independent observer can
    # distinguish zero reflection strength from F3 using per-frame data alone.
    n = len(rows)
    flags = [row[3] for row in rows]
    hud = sum(v[0] for v in flags)
    hybrid = sum(v[1:] == (1,0,0) for v in flags)
    result = dict(applied=sum(v[1] for v in flags),screen_only=sum(v[2] for v in flags),
                  debug=sum(v[3]!=0 for v in flags),hybrid_flags=hybrid,pre_hud=hud,
                  pre_hud_fraction=hud/n if n else None,observer_available=False,
                  independent_hybrid_verified=False,adapter_consistent=bool(n and n==hybrid))
    path = folder/"observed.csv"
    if not path.is_file():
        return result
    expected = {r[0] for r in rows}
    seen,errors = set(),0
    with path.open(encoding="utf-8-sig",newline="") as stream:
        for row in csv.DictReader(stream):
            try:
                frame = int(row["frame"])
                if frame not in expected:
                    continue
                reflection = float(row["reflection"])
                errors += not (frame not in seen and int(row["seq"])==frame%4096
                               and row["valid"]==row["f3"]==row["enabled"]=="1"
                               and row["screen_only"]==row["view"]==row["dh"]=="0"
                               and math.isfinite(reflection) and reflection>0)
                seen.add(frame)
            except (ValueError,KeyError,TypeError):
                errors += 1
    result.update(observer_available=True,observer_missing=len(expected-seen),observer_errors=errors,
                  independent_hybrid_verified=bool(n and expected==seen and not errors))
    return result


def _logs(folder,game):
    # Engine console output may also be mirrored to stderr. Count it only once.
    options = (["qconsole.log","profile/baseoa/qconsole.log","stderr.txt"] if game=="openarena"
               else ["Controls.log","Postal2.log",*[p.name for p in folder.glob("PlayLog*.log")]])
    engine = next((folder/p for p in options if (folder/p).is_file()),None)
    reshade = folder/"ReShade.log"
    out = dict(scope="whole session; log lines have no reliable frame IDs",files=[])
    categories = ("gl_invalid_enum","other_gl_errors","shader_compile_failures","fatal",
                  "reshade_error_lines","other_error_lines","warning_lines")
    totals = Counter({k:0 for k in categories})
    for file in (engine,reshade):
        if not file or not file.is_file():
            continue
        out["files"].append(file.relative_to(folder).as_posix())
        with file.open(encoding="utf8",errors="replace") as lines:
            for line in lines:
                if "GL_INVALID_ENUM" in line:
                    totals["gl_invalid_enum"] += 1
                elif "OpenGL Error:" in line:
                    totals["other_gl_errors"] += 1
                elif re.search(r"failed to compile|compilation failed",line,re.I):
                    totals["shader_compile_failures"] += 1
                elif re.search(r"\bfatal\b|critical error|unhandled exception|access violation|device lost",line,re.I):
                    totals["fatal"] += 1
                elif file==reshade and re.search(r"\|\s*ERROR\s*\|",line):
                    totals["reshade_error_lines"] += 1
                elif re.search(r"\berror\b",line,re.I):
                    totals["other_error_lines"] += 1
                elif re.search(r"\bwarn(?:ing)?s?\b",line,re.I):
                    totals["warning_lines"] += 1
    out.update(totals)
    out["both_logs_present"] = bool(engine and reshade.is_file())
    return out


def analyze(folder: Path, game: str, start: int, end: int):
    """Return JSON-ready statistics and explicit gates for the given closed frame range."""
    if game not in ("openarena","postal2") or start<0 or end<start:
        raise ValueError("Expected openarena or postal2 and a nonnegative inclusive frame range.")
    folder = Path(folder)
    rows,integrity = _read(folder,start,end)
    timing = _timing(rows)
    motion = _motion(rows)
    mode = _mode(folder,rows)
    logs = _logs(folder,game)
    checks = dict(complete=integrity["complete"],duration_60s=timing["seconds"]>=60,
                  valid_camera=bool(rows and not integrity["bad_camera"]),
                  moved_every_10s=motion["all_windows_moved"],
                  hybrid=mode["adapter_consistent"] and (
                      not mode["observer_available"] or mode["independent_hybrid_verified"]),
                  p95_le_33_3ms=bool(rows and timing["p95_ms"]<=33.3),
                  no_fatal_or_compile_failure=not (logs["fatal"] or logs["shader_compile_failures"]))
    notes = ["Inclusive frame intervals. P50 is the median. P95/P99 use nearest rank. No outlier trimming.",
             "Distance is the camera path in engine units. Continuous distance excludes steps >=160.",
             "Movement requires >=1 horizontal unit from the continuous segment start in each of the first six 10 s windows.",
             "Pre-HUD capture depends on HUD draws and is reported separately. A P95 pass does not rule out stalls."]
    if not mode["observer_available"]:
        notes.append("Adapter flags only. Positive reflection strength and the actual preset are not independently verified.")
    if not logs["both_logs_present"]:
        notes.append("Missing engine or ReShade log. Zero counted failures cannot certify a clean launch.")
    if logs["gl_invalid_enum"] or logs["other_gl_errors"] or logs["other_error_lines"] or logs["reshade_error_lines"]:
        notes.append("Nonfatal diagnostics found. Check the session log counts separately from gameplay and timing.")
    if not integrity["complete"]:
        notes.append("Incomplete interval. Statistics are diagnostic only and cannot be used as a passing sample.")
    return dict(game=game,passed=all(checks.values()),checks=checks,timing=timing,motion=motion,
                mode=mode,integrity=integrity,logs=logs,notes=notes)


if __name__=="__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder",type=Path)
    parser.add_argument("game",choices=("openarena","postal2"))
    parser.add_argument("start",type=int)
    parser.add_argument("end",type=int)
    report = analyze(**vars(parser.parse_args()))
    print(json.dumps(report,indent=2,allow_nan=False))
    raise SystemExit(0 if report["passed"] else 1)
