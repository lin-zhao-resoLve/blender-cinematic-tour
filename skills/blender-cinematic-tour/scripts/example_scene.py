"""Build a small fictional campus study in Blender 4.5, with no external assets."""

import argparse
import json
from math import cos, pi, sin
from pathlib import Path
import random
import sys

import bpy
from mathutils import Vector


def surface(name, rgb, rough=0.6, metal=0.0, glow=0.0, texture=0.0, leaf=False):
    mat = bpy.data.materials.new(name)
    mat.diffuse_color = (*rgb, 1)
    mat.use_nodes = True
    tree = mat.node_tree
    new, link = tree.nodes.new, tree.links.new
    bsdf = tree.nodes.get("Principled BSDF")
    bsdf.inputs["Base Color"].default_value = (*rgb, 1)
    bsdf.inputs["Roughness"].default_value = rough
    bsdf.inputs["Metallic"].default_value = metal
    if glow:
        bsdf.inputs["Emission Color"].default_value = (*rgb, 1)
        bsdf.inputs["Emission Strength"].default_value = glow
    if texture:
        # Object coordinates use metres in the batched mesh. Keep noise fixed in space.
        noise = new("ShaderNodeTexNoise")
        noise.inputs["Scale"].default_value = texture
        link(new("ShaderNodeTexCoord").outputs["Object"], noise.inputs["Vector"])
        mix = new("ShaderNodeMixRGB")
        mix.inputs[1].default_value = (*(v * 0.46 for v in rgb), 1)
        mix.inputs[2].default_value = (*rgb, 1)
        link(noise.outputs["Fac"], mix.inputs[0])
        link(mix.outputs[0], bsdf.inputs["Base Color"])
        bump = new("ShaderNodeBump")
        bump.inputs["Distance"].default_value = 0.025
        bump.inputs["Strength"].default_value = 0.38
        link(noise.outputs["Fac"], bump.inputs["Height"])
        link(bump.outputs[0], bsdf.inputs["Normal"])
    if leaf:
        trans = new("ShaderNodeBsdfTranslucent")
        trans.inputs["Color"].default_value = (*rgb, 1)
        mix = new("ShaderNodeMixShader")
        mix.inputs[0].default_value = 0.4
        link(bsdf.outputs[0], mix.inputs[1])
        link(trans.outputs[0], mix.inputs[2])
        link(mix.outputs[0], tree.nodes.get("Material Output").inputs["Surface"])
    return mat


class Batch:
    """Combine thousands of small parts, keeping one editable object per material."""

    def __init__(self):
        self.parts = {}

    def add(self, mat, vertices, faces):
        verts, polys = self.parts.setdefault(mat, ([], []))
        base = len(verts)
        verts.extend(vertices)
        polys.extend(tuple(base + k for k in face) for face in faces)

    def box(self, mat, x, y, z, w, d, h):
        corners = [
            (x + a * w / 2, y + b * d / 2, z + c * h / 2)
            for c in (-1, 1)
            for a, b in ((-1, -1), (1, -1), (1, 1), (-1, 1))
        ]
        self.add(
            mat,
            corners,
            [(3, 2, 1, 0), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)],
        )

    def build(self):
        for mat, (vertices, faces) in self.parts.items():
            mesh = bpy.data.meshes.new(mat.name)
            mesh.from_pydata(vertices, [], faces)
            mesh.materials.append(mat)
            mesh.update()
            obj = bpy.data.objects.new(mat.name, mesh)
            bpy.context.collection.objects.link(obj)


def courtyard():
    rng = random.Random(8)
    parts = Batch()
    box = parts.box
    stone = surface("Limestone", (0.77, 0.66, 0.52), texture=4)
    dark = surface("Anodized bronze", (0.052, 0.054, 0.048), 0.31, 0.63)
    wood = surface("Cedar", (0.39, 0.135, 0.045), texture=7)
    reds = [
        surface(f"Clay {j}", (0.31 * k, 0.077 * k, 0.046 * k), texture=9)
        for j, k in enumerate((0.62, 0.8, 0.95, 1.0, 1.18))
    ]
    glass = [
        surface(f"Glazing {j}", (0.085 * k, 0.16 * k, 0.225 * k), 0.145, 0.65)
        for j, k in enumerate((0.6, 0.9, 1.2, 1.55))
    ]
    lit = surface("Lit rooms", (0.86, 0.52, 0.22), 0.3, 0.25, 0.75)
    light = surface("Soft lamps", (1.0, 0.63, 0.27), glow=5.0)
    lawn = surface("Grass", (0.12, 0.21, 0.047), texture=3)
    paving = surface("Paving", (0.43, 0.407, 0.36), texture=6)
    bark = surface("Bark", (0.095, 0.052, 0.036), texture=5)
    gold, rust, green = [
        [
            surface(f"{name} {k}", tuple(c * v for c in base), leaf=True)
            for k, v in enumerate((0.42, 0.68, 0.86, 1.0))
        ]
        for name, base in (
            ("Amber", (0.95, 0.43, 0.043)),
            ("Maple", (0.72, 0.104, 0.027)),
            ("Olive", (0.27, 0.38, 0.064)),
        )
    ]

    # Recessed bays, reflective windows, independent brick courses and projecting sills.
    box(stone, 0, 6.5, 6.8, 36, 12, 13.6)
    for z in (0.24, 4.36, 8.76, 13.16, 13.62):
        box(stone, 0, 0.05, z, 36.36, 1.32, 0.27)
        box(dark, 0, -0.44, z - 0.17, 36.1, 0.2, 0.075)
    for bay in range(-4, 5):
        x = bay * 4
        for floor in range(3):
            z = 0.35 + floor * 4.4
            for k in (-1, 0, 1):
                pane = lit if rng.random() < 0.07 else rng.choice(glass)
                box(pane, x + k, -0.05, z + 1.83, 0.97, 0.11, 3.65)
            for k in (-1.5, -0.5, 0.5, 1.5):
                box(dark, x + k, -0.15, z + 1.83, 0.075, 0.19, 3.69)
            for dz in (0.0, 2.52, 3.65):
                box(dark, x, -0.17, z + dz, 3.16, 0.18, 0.086)
            box(stone, x, -0.18, z + 3.77, 3.3, 0.56, 0.23)
            if floor:
                box(wood, x, -0.225, z + 0.39, 3.06, 0.075, 0.76)
        for row in range(136):
            pattern = (0.16, 0.32, 0.32, 0.16) if row % 2 else (0.32, 0.32, 0.32)
            left = x - 2.48
            for width in pattern:
                box(
                    rng.choice(reds),
                    left + width / 2,
                    -0.025,
                    0.05 + 0.099 * row,
                    width - 0.008,
                    0.89,
                    0.093,
                )
                left += width
    box(stone, 0, 0.06, 0.1, 36, 0.92, 0.2)
    box(stone, 17.9, -0.03, 6.7, 0.82, 1.0, 13.4)
    for x in (-4, 4):
        box(stone, x, -1.78, 1.85, 0.45, 0.52, 3.7)
    box(dark, 0, -1.28, 3.94, 10.7, 2.85, 0.69)
    box(wood, 0, -1.32, 3.58, 10.65, 2.69, 0.061)
    box(light, 0, -2.46, 3.53, 9.2, 0.045, 0.04)
    for x in (-1.5, 1.5):
        box(glass[1], x, -0.52, 1.79, 2.97, 0.15, 3.6)
        for dx in (-1.45, 0, 1.45):
            box(dark, x + dx, -0.59, 1.79, 0.08, 0.175, 3.6)
        for dx in (-0.13, 0.13):
            box(stone, x + dx, -0.69, 1.31, 0.036, 0.052, 0.8)
            for z in (1.0, 1.62):
                box(dark, x + dx, -0.64, z, 0.04, 0.12, 0.04)
        box(dark, x, -0.60, 2.72, 3.0, 0.15, 0.09)
        box(dark, x, -0.60, 0.1, 3.0, 0.15, 0.18)
    bpy.ops.object.text_add(location=(0, -2.723, 3.95), rotation=(pi / 2, 0, 0))
    label = bpy.context.object.data
    label.body = "D E S I G N    S T U D I O"
    label.align_x = label.align_y = "CENTER"
    label.size, label.extrude, label.bevel_depth = 0.48, 0.018, 0.003
    label.materials.append(stone)

    box(lawn, 0, -9, -0.16, 150, 160, 0.25)
    for i in range(-19, 20):
        for j in range(26):
            if abs(i) < 3 or j < 5 or j in (11, 12, 13):
                box(paving, i, -j - 0.5, -0.05, 0.986, 0.986, 0.1)
    for x in (-5.6, 5.6):
        for dx in (-1.0, 1.0):
            box(dark, x + dx, -4.5, 0.23, 0.12, 0.57, 0.46)
        for j in range(5):
            box(wood, x, -4.8 + j * 0.135, 0.48, 2.65, 0.122, 0.08)
    for x, y in ((-3.9, -10.5), (3.9, -10.5)):
        box(dark, x, y, 1.25, 0.085, 0.085, 2.59)
        box(light, x, y, 2.62, 0.23, 0.23, 0.33)
        box(dark, x, y, 2.83, 0.34, 0.34, 0.08)

    def branch(start, end, radius):
        direction = (end - start).normalized()
        a = direction.orthogonal().normalized()
        b = direction.cross(a)
        verts = [
            p + r * (a * cos(k * pi / 3) + b * sin(k * pi / 3))
            for p, r in ((start, radius), (end, radius * 0.6))
            for k in range(6)
        ]
        parts.add(bark, verts, [(k, (k + 1) % 6, (k + 1) % 6 + 6, k + 6) for k in range(6)])

    def leaf(p, palette, fallen=False):
        phi = rng.uniform(0, 2 * pi)
        axis = Vector((cos(phi), sin(phi), 0 if fallen else rng.uniform(-1, 1)))
        side = Vector((-sin(phi), cos(phi), 0 if fallen else rng.uniform(-1, 1)))
        size = rng.uniform(0.045, 0.084) if fallen else rng.uniform(0.081, 0.172)
        parts.add(
            rng.choice(palette),
            [p + axis * size, p + side * size * 0.59, p - axis * size, p - side * size * 0.59],
            [(0, 1, 2, 3)],
        )

    for x, y, palette in (
        (-8, -6, gold),
        (8, -6, rust),
        (-5, -14, rust),
        (5, -15, gold),
        (-13, -6, green),
        (14, -6, gold),
        (-19, -9, rust),
    ):
        root = Vector((x, y, -0.08))
        top = root + Vector((0.13, 0.07, rng.uniform(5.3, 7.3)))
        branch(root, top, 0.21)
        for k in range(14):
            base = root.lerp(top, rng.uniform(0.34, 0.78))
            angle = 2.4 * k
            crown = base + Vector((2.1 * cos(angle), 2.1 * sin(angle), rng.uniform(1.6, 3.9)))
            branch(base, crown, 0.074)
            for j in range(5):
                twig = crown + Vector((rng.uniform(-1, 1), rng.uniform(-1, 1), rng.uniform(-0.3, 1.45)))
                branch(base.lerp(crown, 0.76), twig, 0.025)
                for _ in range(130):
                    p = twig + Vector((rng.gauss(0, 0.51), rng.gauss(0, 0.51), rng.gauss(0, 0.44)))
                    leaf(p, palette)
        for _ in range(185):
            leaf(Vector((rng.gauss(x, 3.5), rng.gauss(y, 2.6), 0.008)), palette, True)
    parts.build()


def animate(scene):
    world = bpy.data.worlds.new("Late afternoon")
    scene.world = world
    world.use_nodes = True
    bg = world.node_tree.nodes.get("Background")
    bg.inputs["Color"].default_value = (0.53, 0.72, 1.0, 1.0)
    bg.inputs["Strength"].default_value = 0.54
    bpy.ops.object.light_add(type="SUN")
    sun = bpy.context.object
    sun.rotation_euler = Vector((0.87, 0.65, -0.63)).to_track_quat("-Z", "Y").to_euler()
    sun.data.energy, sun.data.angle, sun.data.color = 6.0, 0.036, (1.0, 0.72, 0.45)
    scene.render.engine = "CYCLES"
    scene.cycles.samples = 8
    scene.render.fps = 24
    scene.render.resolution_x, scene.render.resolution_y = 640, 360
    scene.render.resolution_percentage = 100
    scene.frame_start, scene.frame_end = 1, 48
    scene.view_settings.view_transform = "AgX"
    scene.view_settings.look = "AgX - Medium High Contrast"
    bpy.ops.object.camera_add()
    camera = scene.camera = bpy.context.object
    camera.data.lens = 30
    for frame, eye, focus in [
        (1, (-3.0, -23.0, 2.4), (0, 0, 6.5)),
        (24, (-2.0, -22.0, 2.4), (0, 0, 6.5)),
        (25, (7.0, -12.0, 1.55), (0, -1, 3.17)),
        (48, (6.0, -11.5, 1.55), (0, -1, 3.17)),
    ]:
        camera.location = eye
        camera.rotation_euler = (Vector(focus) - Vector(eye)).to_track_quat("-Z", "Y").to_euler()
        camera.keyframe_insert(data_path="location", frame=frame)
        camera.keyframe_insert(data_path="rotation_euler", frame=frame)
    for curve in camera.animation_data.action.fcurves:
        for key in curve.keyframe_points:
            key.interpolation = "CONSTANT" if key.co.x == 24 else "LINEAR"
    scene.frame_set(1)


def build(folder):
    folder.mkdir(parents=True, exist_ok=True)
    blend, manifest = folder / "studio.blend", folder / "tour.json"
    if any(path.exists() or path.is_symlink() for path in (blend, manifest)):
        raise FileExistsError("Use a fresh directory. studio.blend or tour.json already exists.")
    bpy.ops.wm.read_factory_settings(use_empty=True)
    courtyard()
    animate(bpy.context.scene)
    if "FINISHED" not in bpy.ops.wm.save_as_mainfile(filepath=str(blend)):
        raise RuntimeError("Could not save the example")
    plan = {
        "title": "Design Studio · Demo",
        "fps": 24,
        "size": [640, 360],
        "samples": 8,
        "shots": [
            {"name": name, "file": "studio.blend", "start": start, "count": 24, "look": "campus"}
            for name, start in (("Courtyard", 1), ("Entrance", 25))
        ],
    }
    with manifest.open("x", encoding="utf-8") as stream:
        json.dump(plan, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
    print(manifest)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else sys.argv[1:])
    build(args.out.resolve())
