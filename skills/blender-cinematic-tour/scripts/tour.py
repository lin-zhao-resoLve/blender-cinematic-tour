#!/usr/bin/env python3
"""Render trusted .blend shots with Cycles, finish each camera cut separately and verify the film."""

import argparse
import concurrent.futures
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import cv2 as cv

from delivery import publish

HERE = Path(__file__).resolve().parent
CONFIG = Path.home() / ".config" / "blender-cinematic-tour" / "local.json"
DEFAULT_DIR = "neu_boston/film3/output/AutumnLight_Project"


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def dump(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def parse_args():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--project", required=True, help="tour.json, project folder, boston, or demo")
    p.add_argument("--out", required=True, type=Path, help="dedicated results directory")
    p.add_argument(
        "--mode",
        choices=["smoke", "preview", "final"],
        default="smoke",
        help="four center frames per shot, 640px full edit, or manifest quality",
    )
    p.add_argument("--shots", help="1-based comma-separated shot numbers, in edit order")
    p.add_argument(
        "--offline",
        action="store_true",
        help="also generate a self-contained offline.html with embedded downloads",
    )
    p.add_argument("--clay", action="store_true", help="override materials in memory")
    p.add_argument("--no-stabilize", action="store_true")
    p.add_argument("--ambient-only", action="store_true", help="last track only, no titles")
    p.add_argument(
        "--device", default="AUTO", choices=["AUTO", "CPU", "OPTIX", "CUDA", "METAL", "HIP", "ONEAPI"]
    )
    p.add_argument(
        "--gpus", help="comma-separated IDs from the allocated NVIDIA devices, one process per ID"
    )
    p.add_argument("--threads", type=int, default=0, help="CPU threads per Blender worker, 0 for auto")
    p.add_argument("--check", action="store_true", help="check paths and print plan without rendering")
    p.add_argument("--refresh", action="store_true", help="rerender all selected frames")
    backend = p.add_mutually_exclusive_group()
    backend.add_argument("--blender", help="path to Blender executable")
    backend.add_argument("--bpy-python", help="Python executable containing the bpy module")
    return p.parse_args()


def engine(args, config):
    python = args.bpy_python or os.getenv("TOUR_BPY_PYTHON") or config.get("bpy_python")
    executable = args.blender or os.getenv("TOUR_BLENDER")
    if not args.bpy_python and python and not shutil.which(str(python)):
        python = None
    if not executable and not python and importlib.util.find_spec("bpy"):
        python = sys.executable
    if args.bpy_python or (python and not executable):
        if not shutil.which(str(python)):
            raise ValueError("Cannot find --bpy-python")
        return [str(python), "-u"]
    executable = executable or "blender"
    if not shutil.which(executable):
        raise ValueError("Set --blender or --bpy-python to a Blender 4.5 installation")
    return [
        executable,
        "-b",
        "--factory-startup",
        "--disable-autoexec",
        "--python-exit-code",
        "1",
        "-P",
    ]


def invoke(cmd, script, flags, log, gpu=None):
    env = os.environ.copy()
    env["OPENBLAS_NUM_THREADS"] = "1"
    if gpu is not None:
        env["CUDA_VISIBLE_DEVICES"] = gpu
    params = cmd + [str(HERE / script)] + (["--"] if cmd[-1] == "-P" else []) + flags
    with log.open("w") as stream:
        run = subprocess.run(params, stdout=stream, stderr=subprocess.STDOUT, env=env, check=False)
    if run.returncode:
        tail = log.read_text(errors="replace")[-1800:]
        raise RuntimeError(f"Blender exited {run.returncode}. See {log}\n{tail}")


def project_path(name, config, cmd, cache):
    if name == "demo":
        project = cache / (
            "demo-" + hashlib.sha256((HERE / "example_scene.py").read_bytes()).hexdigest()[:12]
        )
        if not (project / "tour.json").exists():
            invoke(cmd, "example_scene.py", ["--out", str(project)], cache / "demo.log")
    elif name == "boston":
        project = Path(os.getenv("TOUR_BOSTON_DIR") or config.get("boston") or DEFAULT_DIR).expanduser()
        if project == Path(DEFAULT_DIR):
            project = next(
                (
                    p / DEFAULT_DIR
                    for p in (Path.cwd(), *Path.cwd().parents, *HERE.parents)
                    if (p / DEFAULT_DIR).is_dir()
                ),
                project,
            )
    else:
        project = Path(name).expanduser()
    manifest = project if project.suffix == ".json" else project / "tour.json"
    if not manifest.is_file() and name == "boston" and (project / "01.blend").is_file():
        return project.resolve(), load(HERE.parent / "presets" / "boston.json")
    if not manifest.is_file():
        raise FileNotFoundError(f"No manifest {manifest}. Supply --project DIR or set TOUR_BOSTON_DIR.")
    return manifest.parent.resolve(), load(manifest)


def integer(value, field, minimum=1):
    if type(value) is not int or value < minimum:
        raise ValueError(f"{field} must be an integer >= {minimum}")
    return value


def dimensions(size):
    if (
        not isinstance(size, list)
        or len(size) != 2
        or any(type(v) is not int or v < 64 or v % 2 for v in size)
    ):
        raise ValueError("Use even image dimensions of at least 64 pixels")
    return tuple(size)


def make_plan(base, cfg, args):
    def asset(name):
        path = (base / name).resolve()
        if not path.is_file():
            raise FileNotFoundError(f"Missing project file {path}")
        return path

    fps = integer(cfg.get("fps", 24), "fps")
    original = dimensions(cfg.get("size", [1920, 1080]))
    limit = {"smoke": 320, "preview": 640, "final": original[0]}[args.mode]
    scale = min(1, limit / original[0])
    size = tuple(max(64, round(v * scale / 2) * 2) for v in original)
    shots = cfg["shots"]
    if not isinstance(shots, list) or not shots:
        raise ValueError("Expected a nonempty shots array")
    selected = [int(x) for x in args.shots.split(",")] if args.shots else list(range(1, len(shots) + 1))
    if len(set(selected)) != len(selected) or not all(1 <= s <= len(shots) for s in selected):
        raise ValueError("--shots must contain unique, existing shot numbers")
    if args.threads < 0:
        raise ValueError("--threads must be nonnegative")
    takes, offset = {}, 0
    for number, shot in enumerate(shots, 1):
        count = integer(shot["count"], "count")
        first = integer(shot["start"], "start", 0)
        take_offset, offset = offset, offset + count
        if number not in selected:
            continue
        source = asset(shot["file"])
        if source.suffix.lower() != ".blend":
            raise ValueError(f"Expected a .blend file, got {source.name}")
        samples = integer(shot.get("samples", cfg.get("samples", 64)), "samples")
        full = dimensions(shot.get("render_size", list(original)))
        if full[0] * original[1] != full[1] * original[0] or full[0] < original[0]:
            raise ValueError(
                "render_size must match the film aspect ratio and be at least the output size"
            )
        look = shot.get("look", "neutral")
        if look not in ["neutral", "campus"] + [f"boston-{j:02}" for j in range(1, 11)]:
            raise ValueError(f"Unknown look {look}")
        if args.mode == "smoke":
            first += max(0, (count - 4) // 2)
            count = min(4, count)
        if args.mode != "final":
            full, samples = size, min(samples, 3 if args.mode == "smoke" else 8)
        show_titles = args.mode != "smoke" and not args.clay and not args.ambient_only
        overlay = asset(shot["overlay"]) if shot.get("overlay") and show_titles else None
        takes[number] = dict(
            number=number,
            name=shot.get("name", source.stem),
            offset=take_offset,
            count=count,
            overlay=overlay,
            look="neutral" if args.clay else look,
            job=dict(
                blend=str(source),
                frames=list(range(first, first + count)),
                width=full[0],
                height=full[1],
                samples=samples,
                fps=fps,
                device=args.device,
                clay=args.clay,
                threads=args.threads,
            ),
        )
    tracks = cfg.get("audio", [])
    if args.ambient_only:
        tracks = tracks[-1:]
    audio = [] if args.mode == "smoke" else [asset(p) for p in tracks]
    credits = asset(cfg["credits_file"]).read_text(encoding="utf-8") if cfg.get("credits_file") else ""
    return dict(
        title=str(cfg.get("title", base.name)),
        size=size,
        fps=fps,
        audio=audio,
        credits=credits,
        fade_out=integer(cfg.get("fade_out", 0), "fade_out", 0) if selected[-1] == len(shots) else 0,
        takes=[takes[k] for k in selected],
    )


def devices(args):
    if not args.gpus:
        return [None]
    ids = args.gpus.split(",")
    if len(set(ids)) != len(ids) or not all(i.isdigit() for i in ids):
        raise ValueError("Specify distinct numeric NVIDIA IDs, e.g. --gpus 0,1")
    if args.device not in ("AUTO", "OPTIX", "CUDA"):
        raise ValueError("--gpus requires an NVIDIA backend")
    visible = os.getenv("CUDA_VISIBLE_DEVICES")
    if visible is not None and not set(ids) <= set(visible.split(",")):
        raise ValueError("Requested a GPU outside CUDA_VISIBLE_DEVICES")
    if args.device == "AUTO":
        args.device = "OPTIX"
    return ids


def stamp(files):
    h = hashlib.sha256()
    for p in sorted(files):
        stat = p.stat()
        h.update(f"{p} {stat.st_mtime_ns} {stat.st_size}\n".encode())
    return h.hexdigest()


def render_all(cmd, base, plan, cache, ids, args):
    media = stamp(p for p in (base / "media").rglob("*") if p.is_file())
    renderer = (HERE / "render.py").read_bytes()
    tasks = []
    for take in plan["takes"]:
        job = take["job"]
        key = json.dumps([job, cmd, media, stamp([Path(job["blend"])])], sort_keys=True)
        token = hashlib.sha256(key.encode() + renderer).hexdigest()[:20]
        dest = cache / f"shot-{take['number']:02}-{token}"
        dest.mkdir(parents=True, exist_ok=True)
        paths = [dest / f"{i:06d}.png" for i in job["frames"]]
        take["paths"] = paths
        remaining = []
        for frame, path in zip(job["frames"], paths):
            img = cv.imread(str(path)) if path.is_file() and not args.refresh else None
            if img is None or img.shape[:2] != (job["height"], job["width"]):
                remaining.append(frame)
        if remaining:
            tasks.append((job, dest, remaining))
        print(f"Shot {take['number']:02}  {len(remaining)}/{take['count']} to render", flush=True)

    def run(queue, gpu):
        for job, dest, remaining in queue:
            spec = dest / "job.json"
            dump(spec, dict(job, output=str(dest), frames=remaining))
            invoke(cmd, "render.py", ["--job", str(spec)], dest / "render.log", gpu)
            if not all((dest / f"{n:06d}.png").is_file() for n in remaining):
                raise RuntimeError(f"Incomplete render in {dest}")

    queues = [[] for _ in ids]
    loads = [0] * len(ids)
    for task in sorted(
        tasks, key=lambda item: -len(item[2]) * item[0]["width"] ** 2 * item[0]["samples"]
    ):
        k = loads.index(min(loads))
        queues[k].append(task)
        loads[k] += len(task[2]) * task[0]["width"] ** 2 * task[0]["samples"]
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(ids)) as pool:
        futures = [pool.submit(run, q, gpu) for q, gpu in zip(queues, ids) if q]
        for f in futures:
            f.result()


def main():
    args = parse_args()
    cv.setNumThreads(1)
    for program in ("ffmpeg", "ffprobe"):
        if not shutil.which(program):
            raise ValueError(f"Missing {program} on PATH")
    out = args.out.expanduser().resolve()
    if out.exists() and any(out.iterdir()) and not (out / ".tour-cache").is_dir():
        raise ValueError("Choose an empty output directory dedicated to this run")
    cache = out / ".tour-cache"
    cache.mkdir(parents=True, exist_ok=True)
    config = load(CONFIG) if CONFIG.exists() else {}
    cmd = engine(args, config)
    ids = devices(args)
    base, cfg = project_path(args.project, config, cmd, cache)
    plan = make_plan(base, cfg, args)
    count = sum(t["count"] for t in plan["takes"])
    print(
        f"{plan['title']} | {args.mode} | {len(plan['takes'])} shots | {count} frames | {plan['size']} | {plan['fps']} fps",
        flush=True,
    )
    if args.check:
        return
    render_all(cmd, base, plan, cache, ids, args)
    publish(out, plan, args)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, KeyError, OSError, RuntimeError, subprocess.CalledProcessError) as exc:
        sys.exit(f"Tour failed: {exc}")
