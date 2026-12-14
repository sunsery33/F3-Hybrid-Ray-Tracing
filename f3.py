"""Play the pinned build or create a fresh, offline F3 experiment."""
import argparse
from datetime import datetime
from pathlib import Path
import subprocess
import sys

import release


GAMES = ("openarena", "postal2")
PRESETS = {"f2": "01-Original.ini", "f3": "02-Hybrid.ini",
           "f4": "04-DH-Play.ini", "f5": "05-DH-Classic.ini"}
MAPS = ("oa_dm1", "oa_rpg3dm2")


def play(game, dry_run):
    release.verify(installed=True)
    if game == "openarena":
        base = release.OA / "Game"
        folder = release.OA / "Play"
        settings = dict(fs_basepath=base, fs_homepath=base/"profile", r_fullscreen=0,
                        r_mode=-1, r_customwidth=1280, r_customheight=720, r_ignorehwgamma=1,
                        r_gamma=1.35, net_enabled=0, sv_public=0, com_introplayed=1)
        cmd = [str(folder / "openarena.exe")]
        for key, value in settings.items():
            cmd.extend(["+set", key, str(value)])
        cmd.extend(["+exec", "compare_play.cfg"])
    else:
        folder = release.POSTAL / "unpacked/F3_Play"
        cmd = [str(folder / "Postal2.exe"), "suburbs-demo.fuk", "-windowed", "-nosplash",
               "-nointro", "-nosound", "ini=F3Game.ini", "userini=F3User.ini", "log=Controls.log"]
    print(subprocess.list2cmdline(cmd))
    if not dry_run:
        subprocess.Popen(cmd, cwd=folder, env=release.environment())


def experiment(script, *args):
    python = release.WORKSPACE / "dlss5_stereo_pilot/.venv/Scripts/python.exe"
    if not python.is_file():
        python = Path(sys.executable)
    subprocess.run([str(python), "-B", str(script), *args], check=True, env=release.environment())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    cmd = parser.add_subparsers(dest="action", required=True)
    cmd.add_parser("publish", help="Back up and install the current build for both games.")
    cmd.add_parser("verify", help="Check sources, runtime binaries and both installations.")
    player = cmd.add_parser("play")
    player.add_argument("game", choices=GAMES)
    player.add_argument("--dry-run", action="store_true")
    cmd.add_parser("check", help="Exercise mode changes and cross-check the frame log.").add_argument("game", choices=GAMES)
    cmd.add_parser("probe", help="Capture POSTAL 2 OpenGL matrices in an isolated copy.")
    compare = cmd.add_parser("compare", help="Replay the same recorded OpenArena camera path.")
    compare.add_argument("--map", choices=MAPS)
    compare.add_argument("--modes", nargs="+", choices=PRESETS, default=["f2", "f3", "f4"])
    compare.add_argument("--images", action="store_true", help="Save frame pairs instead of timing.")
    compare.add_argument("--keys", action="store_true", help="Also test the mode keys.")
    compare.add_argument("--dry-run", action="store_true")
    panel = cmd.add_parser("offscreen", help="OpenArena panel test with four lighting conditions per mode.")
    panel.add_argument("--modes", nargs="+", choices=("new", "p1", "f7", "old", "dh"), default=["new", "f7", "old", "dh"])
    panel.add_argument("--dry-run", action="store_true")
    cmd.add_parser("ablation",help="Measure F3 static noise, edge width and specular history decay.")
    cmd.add_parser("clock",help="Validate the GPU voxel lifetime at 30, 60, 125 and 200 FPS caps.")
    cmd.add_parser("stages",help="Collect separate diagnostic GPU timings on the OpenArena replay.")
    cmd.add_parser("surface",help="Compare P1, P2 and F7 with paired specular readbacks in the panel room.")
    cmd.add_parser("confidence",help="Remove and restore a cached surface in an isolated depth test.")
    cmd.add_parser("materials",help="Compare roughness estimates with neutral responses at three game viewpoints.")
    perf=cmd.add_parser("performance",help="Benchmark a fixed world-rendering window without image readbacks.")
    perf.add_argument("game",choices=GAMES)
    perf.add_argument("--repeat",type=int,default=2)
    perf.add_argument("--modes",nargs="+",choices=("f2","f3","f7","nocache","a","b","c"))
    args = parser.parse_args()
    if args.action == "publish":
        info = release.publish()
        print("Published", info["name"], info["shader"])
        return
    if args.action == "play":
        play(args.game, args.dry_run)
        return
    info = release.verify(installed=True)
    print("Verified", info["name"], info["shader"], flush=True)
    if args.action == "verify":
        return
    studies={"ablation":"ablation/study.py","clock":"clock_test.py","confidence":"confidence/study.py",
             "materials":"materials/study.py","surface":"surface/paired.py",
             "performance":"performance/run.py","stages":"performance/stages.py"}
    if args.action in studies:
        extra=[]
        label=args.action
        if args.action=="performance":
            if args.repeat<1 or (args.modes and len(set(args.modes))!=len(args.modes)):
                parser.error("Specify a positive repeat count and unique modes.")
            label+="-"+args.game
            extra=["--game",args.game,"--repeat",str(args.repeat)]
            if args.modes:
                extra.extend(["--modes",*args.modes])
        out=release.new_run(label,vars(args))
        experiment(release.ROOT/"experiments"/studies[args.action],"--output",str(out/"data"),*extra)
        if args.action=="surface":
            experiment(release.ROOT/"experiments/surface/compare.py","--input",str(out/"data"),
                       "--output",str(out/"comparison"))
        return
    if args.action == "probe":
        name = datetime.now().strftime("probe_%Y%m%d_%H%M%S_%f")
        print("Run folder", release.POSTAL / "runs" / name, flush=True)
        experiment(release.POSTAL / "native/check.py", name, "--probe")
        return
    if args.action == "check":
        from experiments.smoke import smoke
        smoke(args.game, release.new_run(args.game + "-check", vars(args)))
        return
    if len(set(args.modes)) != len(args.modes):
        parser.error("Choose each mode only once.")
    if args.action == "offscreen":
        output = release.ROOT / "results/preflight" if args.dry_run else release.new_run("offscreen", vars(args))
        experiment(release.ROOT / "experiments/openarena/run.py", "--output", str(output / "panel"),
                   "--modes", *args.modes, *(["--dry-run"] if args.dry_run else []))
    else:
        from experiments.openarena.compare import replay
        maps = [args.map] if args.map else MAPS
        if args.dry_run:
            print("Maps", *maps, "presets", *(PRESETS[m] for m in args.modes))
            return
        output = release.new_run("compare", vars(args))
        for scene in maps:
            for mode in args.modes:
                replay(scene, PRESETS[mode], output / (scene + "-" + mode), args.images)
        if args.keys:
            from experiments.smoke import smoke
            (output / "keys").mkdir()
            smoke("openarena", output / "keys")


if __name__ == "__main__":
    main()
