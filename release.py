"""Pinned inputs for both players and for new experiment directories."""
from datetime import datetime
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import tempfile

ROOT = Path(__file__).resolve().parent
WORKSPACE = ROOT.parent
OA = WORKSPACE / "openarena_gi_comparison"
POSTAL = WORKSPACE / "postal2_f3_test"
CORE = ROOT / "core/ArenaLighting.fx"
BUILD = ROOT / "runtime/build"
PRESETS = ROOT / "presets"
LOCK = ROOT / "release.json"
TARGETS = {
    OA / "Play/rt_shaders/ArenaLighting.fx": CORE,
    POSTAL / "unpacked/F3_Play/effects/ArenaLighting.fx": CORE,
    # F3System is a historical OpenArena-adapter port. Leave its original
    # shader paired with that adapter, which cannot supply the time uniform.
    OA / "Play/camera.addon32": BUILD / "openarena/camera.addon32",
    POSTAL / "unpacked/F3_Play/postal.addon32": BUILD / "postal2/postal.addon32",
    POSTAL / "native/postal.addon32": BUILD / "postal2/postal.addon32",
    POSTAL / "native/probe.addon32": BUILD / "postal2/probe.addon32",
    OA / "Play/ReShade.ini": PRESETS / "openarena/ReShade.ini",
    POSTAL / "unpacked/F3_Play/ReShade.ini": PRESETS / "postal2/ReShade.ini",
    OA / "Game/presets/01-Original.ini": PRESETS / "openarena/01-Original.ini",
    OA / "Game/presets/02-Hybrid.ini": PRESETS / "openarena/02-Hybrid.ini",
    OA / "Game/profile/baseoa/compare_play.cfg": PRESETS / "openarena/compare_play.cfg",
    OA / "Play/04-DH-Play.ini": PRESETS / "openarena/04-DH-Play.ini",
    OA / "Play/05-DH-Classic.ini": PRESETS / "openarena/05-DH-Classic.ini",
    POSTAL / "unpacked/F3_Play/original.ini": PRESETS / "postal2/original.ini",
    POSTAL / "unpacked/F3_Play/hybrid.ini": PRESETS / "postal2/hybrid.ini",
    POSTAL / "unpacked/F3_Play/matte.ini": PRESETS / "postal2/matte.ini",
}


def digest(path):
    with path.open("rb") as stream:
        return sha256(stream.read()).hexdigest()


def relative(path):
    return path.relative_to(WORKSPACE).as_posix()


def environment():
    env = os.environ.copy()
    for key in ("F3_OBSERVE","F3_SCREEN","F3_MATRIX_LOG","F3_AUDIT","OA_RT_METRICS","OA_COMPARE_CAPTURE",
                "F3_GPU_LOG","F3_GRID_LOG","F3_TIME_LOG","F3_ABLATION","F3_CONFIDENCE",
                "F3_DEPTH_LOG","F3_DEBUG_GL","F3_READ_GUIDE"):
        env.pop(key, None)
    env.update(SDL_MOUSE_RELATIVE_MODE_WARP="0",SDL12COMPAT_USE_GAME_CONTROLLERS="0")
    return env


def inputs():
    files = [CORE, ROOT/"versions/openarena-v2/ArenaLighting.fx", ROOT/"f3.py", ROOT/"release.py",
             OA/"Play/rt_shaders/dh_uber_rt.fx", OA/"Play/rt_shaders/ReShade.fxh",
             OA/"Play/opengl32.dll", POSTAL/"unpacked/F3_Play/opengl32.dll",
             OA/"Play/openarena.exe", POSTAL/"unpacked/F3_Play/Postal2.exe",
             WORKSPACE/"openarena_offscreen_test/capture.addon32",
             WORKSPACE/"openarena_offscreen_test/capture.cpp",
             WORKSPACE/"openarena_offscreen_test/offscreen-room.pk3",
             OA/"results/ab_oa_dm1.dm_71", OA/"results/ab_oa_rpg3dm2.dm_71",
             BUILD/"tests/observe.addon32", ROOT/"runtime/build.cmd",
             POSTAL/"native/audit.py", POSTAL/"native/check.py"]
    files.extend([OA/"Game/rt_shaders/dh_rt_noise.png", OA/"Game/rt_shaders/dh_bluenoise.png",
                  OA/"test/run_comparison.py", WORKSPACE/"openarena_offscreen_test/run_test.py",
                  POSTAL/"stage.py", POSTAL/"trial.py", POSTAL/"unpacked/System/Postal2.exe"])
    files.extend(TARGETS.values())
    files.extend([ROOT/"versions/openarena-v3.1/ArenaLighting.fx",OA/"test/capture.addon32",
                  ROOT/"experiments/confidence/build/confidence.addon32",
                  ROOT/"experiments/confidence/confidence.cpp",ROOT/"experiments/confidence/build.cmd",
                  ROOT/"experiments/materials/material.fxh"])
    history = ROOT / "versions/openarena-v3.2.1"
    files.extend(history / name for name in ("ArenaLighting.fx", "release.json", "release.py",
                                            "tests/test_p2.py.bak", "tests/test_stability.py.bak"))
    files.extend((ROOT/"runtime").glob("*/*.cpp"))
    files.extend((ROOT/"runtime/shared").glob("*.hpp"))
    files.extend([BUILD/"tests/gpu.addon32",ROOT/"experiments/ablation/build/paired.addon32",
                  ROOT/"experiments/ablation/build.cmd"])
    files.extend(PRESETS.glob("*/*.*"))
    files.extend((ROOT/"experiments").rglob("*.py"))
    return {relative(p): digest(p) for p in sorted(set(files))}


def installed_matches(dst, src):
    if not dst.is_file():
        return False
    if dst.name != "ReShade.ini":
        return digest(dst)==digest(src)
    # ReShade writes its overlay layout and current selection on exit.
    def important(path):
        keys={"StartupPresetPath","EffectSearchPaths","TextureSearchPaths","PreprocessorDefinitions","AutoSavePreset",
              "PresetShortcutPaths","PresetShortcutKeys","DepthCopyBeforeClears","DepthCopyAtClearIndex","DisabledAddons"}
        return {k:v for k,_,v in (line.partition("=") for line in path.read_text(encoding="utf-8-sig").splitlines()) if k in keys}
    return important(src)==important(dst)


def verify(installed=False):
    release = json.loads(LOCK.read_text(encoding="utf8"))
    current = inputs()
    mismatch = [p for p in set(current) | set(release["files"])
                if current.get(p) != release["files"].get(p)]
    if installed:
        mismatch.extend(relative(p) for p, src in TARGETS.items() if not installed_matches(p, src))
    if mismatch:
        raise RuntimeError("Release differs from pinned files:\n" + "\n".join(sorted(mismatch)))
    return release


def publish():
    """Install only the pinned runtime payloads. Preserve changed files for rollback."""
    info = inputs()
    release = {"name":"F3-v3.3.0", "shader":info[relative(CORE)], "files":info}
    changed = [(dst,src) for dst,src in TARGETS.items()
               if not dst.is_file() or digest(dst)!=info[relative(src)]]
    if LOCK.exists() and not changed and json.loads(LOCK.read_text()) == release:
        return verify(installed=True)
    backup = ROOT / "versions" / datetime.now().strftime("before-%Y%m%d-%H%M%S-%f")
    backup.mkdir()
    staged = {}
    applied = []
    try:
        for dst,src in [*changed,(LOCK,None)]:
            if dst.is_symlink() or not dst.resolve().is_relative_to(WORKSPACE):
                raise ValueError(dst)
            if dst.exists():
                original = backup / relative(dst)
                original.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(dst, original)
            with tempfile.NamedTemporaryFile(dir=dst.parent, delete=False) as tmp:
                staged[dst] = Path(tmp.name)
                if src is None:
                    tmp.write(json.dumps(release,indent=2).encode("utf8"))
                else:
                    tmp.write(src.read_bytes())
            if src and digest(staged[dst]) != info[relative(src)]:
                raise RuntimeError(f"Changed during publish: {src}")
        for dst,stage in staged.items():
            stage.replace(dst)
            applied.append(dst)
        return verify(installed=True)
    except BaseException:
        for dst in reversed(applied):
            original = backup / relative(dst)
            if original.is_file():
                shutil.copy2(original,dst)
            else:
                dst.unlink(missing_ok=True)
        raise
    finally:
        for stage in staged.values():
            stage.unlink(missing_ok=True)


def new_run(label, arguments):
    info = verify()
    folder = ROOT / "results" / (datetime.now().strftime("%Y%m%d-%H%M%S-%f-")+label)
    folder.mkdir(parents=True)
    info.update(command=label, arguments=arguments)
    (folder / "manifest.json").write_text(json.dumps(info,indent=2), encoding="utf8")
    print("Run folder",folder,flush=True)
    return folder
