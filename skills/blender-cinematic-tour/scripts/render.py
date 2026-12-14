"""Render one trusted Blender scene in an isolated process. Never save the scene."""

import argparse
import json
import os
from pathlib import Path
import sys
import tempfile

import bpy


GPU_TYPES = ("OPTIX", "CUDA", "METAL", "HIP", "ONEAPI")


def choose_device(scene, requested):
    """Use only the selected backend, respecting the worker's visible GPUs."""
    if requested not in (*GPU_TYPES, "CPU", "AUTO"):
        raise ValueError(f"Unknown Cycles device {requested!r}")
    prefs = bpy.context.preferences.addons["cycles"].preferences
    for backend in GPU_TYPES if requested == "AUTO" else (requested,):
        if backend == "CPU":
            break
        try:
            prefs.compute_device_type = backend
            prefs.refresh_devices()
        except (TypeError, ValueError, RuntimeError):
            continue
        if not any(d.type == backend for d in prefs.devices):
            continue
        for d in prefs.devices:
            d.use = d.type == backend
        scene.cycles.device = "GPU"
        scene.cycles.denoiser = "OPTIX" if backend == "OPTIX" else "OPENIMAGEDENOISE"
        return backend
    if requested not in ("CPU", "AUTO"):
        raise RuntimeError(f"Cycles {requested} is unavailable. Check the driver or choose AUTO.")
    scene.cycles.device = "CPU"
    scene.cycles.denoiser = "OPENIMAGEDENOISE"
    scene.cycles.denoising_use_gpu = False
    return "CPU"


def check_assets():
    """Fail before rendering magenta textures or frozen mesh animations."""
    required = set()
    for image in bpy.data.images:
        if not image.users or image.packed_file or image.source in {"GENERATED", "VIEWER"}:
            continue
        path = bpy.path.abspath(image.filepath, library=image.library)
        if image.source == "TILED":
            for tile in image.tiles:
                v, u = divmod(tile.number - 1001, 10)
                required.add(
                    path.replace("<UDIM>", str(tile.number)).replace("<UVTILE>", f"u{u + 1}_v{v + 1}")
                )
        else:
            required.add(path)
    for obj in bpy.data.objects:
        for mod in obj.modifiers:
            if mod.type == "MESH_CACHE" and mod.show_render:
                required.add(bpy.path.abspath(mod.filepath, library=obj.library))
    for lib in bpy.data.libraries:
        if not lib.packed_file:
            required.add(bpy.path.abspath(lib.filepath, library=lib.parent))
    missing = sorted(p or "(empty path)" for p in required if not Path(p).is_file())
    if missing:
        raise FileNotFoundError(
            f"Missing {len(missing)} texture, linked library or mesh cache files. "
            "Restore the scene's media directory or relink these assets.\n" + "\n".join(missing[:12])
        )
    return len(required)


def configure(scene, job):
    r = scene.render
    r.engine = "CYCLES"
    r.resolution_percentage = 100
    r.resolution_x, r.resolution_y = job["width"], job["height"]
    r.fps, r.fps_base = job["fps"], 1.0
    r.use_border = r.use_multiview = r.use_sequencer = r.use_stamp = False
    r.image_settings.file_format = "PNG"
    r.image_settings.color_mode = "RGB"
    r.image_settings.color_depth = "8"
    r.image_settings.compression = 10
    r.threads_mode = "FIXED" if job["threads"] else "AUTO"
    if job["threads"]:
        r.threads = job["threads"]

    # Leave lights, camera animation, color transform and depth-based haze intact.
    # Suppress sidecar files saved by compositor Output File nodes in the source.
    trees = [s.node_tree for s in bpy.data.scenes if s.node_tree]
    trees.extend(t for t in bpy.data.node_groups if t.type == "COMPOSITING")
    for tree in trees:
        for node in tree.nodes:
            if node.type == "OUTPUT_FILE":
                node.mute = True
    cycles = scene.cycles
    cycles.samples = job["samples"]
    cycles.adaptive_min_samples = min(cycles.adaptive_min_samples, cycles.samples)
    cycles.use_denoising = True
    for layer in scene.view_layers:
        layer.samples = 0  # use the scene budget even if the file sets a layer override
    if job["clay"]:
        clay = bpy.data.materials.new("Clay preview")
        clay.use_nodes = True
        bsdf = clay.node_tree.nodes.get("Principled BSDF")
        bsdf.inputs["Base Color"].default_value = (0.65, 0.65, 0.65, 1.0)
        bsdf.inputs["Roughness"].default_value = 0.84
        for layer in scene.view_layers:
            layer.material_override = clay
    return choose_device(scene, job["device"])


def render(job):
    frames = job["frames"]
    if not frames or any(type(f) is not int for f in frames):
        raise ValueError("Expected a nonempty list of integer frame numbers")
    if min(job[k] for k in ("width", "height", "fps", "samples")) < 1 or job["threads"] < 0:
        raise ValueError("Invalid render dimensions, fps, samples or threads")
    blend = Path(job["blend"]).resolve(strict=True)
    dest = Path(job["output"])
    dest.mkdir(parents=True, exist_ok=True)
    loaded = bpy.ops.wm.open_mainfile(filepath=str(blend), load_ui=False, use_scripts=False)
    if "FINISHED" not in loaded:
        raise RuntimeError(f"Failed to load {blend}")
    scene = bpy.context.scene
    assets = check_assets()
    device = configure(scene, job)
    cameras = []
    print(f"Cycles {device}, {len(frames)} frame(s), {assets} external assets", flush=True)
    with tempfile.TemporaryDirectory(prefix=".render-", dir=dest.resolve()) as stage:
        for frame in frames:
            scene.frame_set(frame)
            if scene.camera is None:
                raise RuntimeError(f"No active camera at frame {frame}")
            if scene.camera.name not in cameras:
                cameras.append(scene.camera.name)
            tmp = Path(stage) / f"{frame:06d}.png"
            scene.render.filepath = str(tmp)
            result = bpy.ops.render.render(write_still=True)
            if "FINISHED" not in result or not tmp.is_file():
                raise RuntimeError(f"Render failed at frame {frame}")
            os.replace(tmp, dest / tmp.name)
            print(f"Rendered {tmp.name}", flush=True)
        report = {k: job[k] for k in ("frames", "width", "height", "samples", "fps", "threads", "clay")}
        report.update(
            blend=blend.name,
            camera=cameras[0],
            cameras=cameras,
            device=device,
            blender=bpy.app.version_string,
            assets_checked=assets,
            denoiser=scene.cycles.denoiser,
            adaptive_min=scene.cycles.adaptive_min_samples,
            motion_blur=scene.render.use_motion_blur,
            view_transform=scene.view_settings.view_transform,
        )
        tmp = Path(stage) / "render.json"
        tmp.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, dest / tmp.name)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--job", required=True, type=Path)
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else sys.argv[1:])
    render(json.loads(args.job.read_text(encoding="utf-8")))
