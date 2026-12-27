"""Bake a tiled, time-aligned score to a self-contained Blender 5 project."""

import argparse
from array import array
from bisect import bisect_right
from collections import defaultdict
import json
import math
from pathlib import Path
import sys

import bpy
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parent))
from preview import configure_preview


def options():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    parser.add_argument("--audio", type=Path)
    parser.add_argument("--fps", type=int, default=24)
    parser.add_argument("--width", type=int, default=1280)
    parser.add_argument("--height", type=int, default=720)
    parser.add_argument("--samples", type=int, default=16)
    parser.add_argument("--hop-scale", type=float, default=0.8)
    parser.add_argument("--look-ahead", type=float, default=0.35)
    parser.add_argument("--view-width", type=float, default=11.5)
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:])
    if min(args.fps, args.samples, args.view_width) <= 0 or min(args.width, args.height) < 4:
        parser.error("Invalid frame rate, sample count, view width or image dimensions")
    if not all(math.isfinite(v) and v >= 0 for v in
               (args.hop_scale, args.look_ahead, args.view_width)):
        parser.error("Motion parameters must be finite and nonnegative")
    return args


if not bpy.app.background or bpy.data.filepath:
    raise RuntimeError("Run glass_score.py to build in a fresh background Blender instance.")
A = options()
source = A.input.resolve()
score = json.loads(source.read_text(encoding="utf-8"))
width, height = score["width_px"], score["height_px"]
events = sorted(score["events"], key=lambda e: e["time"])
if not events or not score["tiles"] or score["end_time"] <= score["start_time"]:
    raise ValueError("Expected a nonempty score and a positive duration")
for e in events:
    if e["voice"] not in ("left", "right") or e["duration"] <= 0:
        raise ValueError("Each event needs a hand and a positive duration")
    if not (0 <= e["x_px"] <= width and 0 <= e["y_px"] <= height):
        raise ValueError("Notehead outside the score")

SCALE = 0.147 / score["staff_space_px"]
W, H = width * SCALE, height * SCALE
RADIUS = 0.147 * 0.48 * 1.7
TRAIL_SECONDS = 0.65
TRAIL_POINTS = 24
COLORS = {"right": (1.0, 0.39, 0.055, 1), "left": (0.10, 0.57, 1.0, 1)}
START = score["start_time"]
FRAMES = max(1, math.ceil((score["end_time"] - START) * A.fps))
TIMES = [START + i / A.fps for i in range(FRAMES)]


def pos(event):
    return Vector(((event["x_px"] - width / 2) * SCALE,
                   (height / 2 - event["y_px"]) * SCALE,
                   RADIUS + 0.015))


def material(name, color, emission=0, metallic=0, roughness=0.45):
    mat = bpy.data.materials.new(name)
    if not mat.node_tree:
        mat.use_nodes = True
    shader = mat.node_tree.nodes.get("Principled BSDF")
    shader.inputs["Base Color"].default_value = color
    shader.inputs["Metallic"].default_value = metallic
    shader.inputs["Roughness"].default_value = roughness
    shader.inputs["Emission Color"].default_value = color
    shader.inputs["Emission Strength"].default_value = emission
    return mat


def sphere(name, mat):
    bpy.ops.mesh.primitive_uv_sphere_add(segments=24, ring_count=12, radius=1)
    obj = bpy.context.object
    obj.name = name
    obj.data.materials.append(mat)
    for poly in obj.data.polygons:
        poly.use_smooth = True
    return obj


def trail(name, mat):
    curve = bpy.data.curves.new(name, "CURVE")
    curve.dimensions = "3D"
    curve.bevel_depth = RADIUS * 0.47
    curve.bevel_resolution = 3
    spline = curve.splines.new("POLY")
    spline.points.add(TRAIL_POINTS - 1)
    obj = bpy.data.objects.new(name, curve)
    bpy.context.collection.objects.link(obj)
    curve.materials.append(mat)
    return curve


bpy.ops.object.select_all(action="SELECT")
bpy.ops.object.delete(use_global=False)
S = bpy.context.scene
S.name = "Glass Score"
S.render.engine = "BLENDER_EEVEE"
S.render.resolution_x = A.width
S.render.resolution_y = A.height
S.render.resolution_percentage = 100
S.render.fps = A.fps
S.render.image_settings.file_format = "PNG"
S.render.image_settings.color_mode = "RGB"
S.render.filepath = "//frames/frame_"
# Blender embeds file paths in image metadata even without a visible stamp.
S.render.use_stamp_filename = False
S.frame_start = 1
S.frame_end = FRAMES
S.eevee.taa_render_samples = A.samples
S.eevee.use_raytracing = False
if not S.world.node_tree:
    S.world.use_nodes = True
background = next(n for n in S.world.node_tree.nodes if n.type == "BACKGROUND")
background.inputs["Color"].default_value = (0.10, 0.13, 0.20, 1)
background.inputs["Strength"].default_value = 0.10
S.view_settings.view_transform = "AgX"
S.view_settings.look = "AgX - Medium High Contrast"

black = material("Black exhibition ground", (0.010, 0.014, 0.022, 1),
                 metallic=0.06, roughness=0.38)
bpy.ops.mesh.primitive_plane_add(size=2, location=(0, 0, -0.25))
floor = bpy.context.object
floor.name = "Black background"
floor.scale = (max(40, W), max(40, H), 1)
floor.data.materials.append(black)

# A single slab keeps reflections continuous at tile boundaries.
glass = material("Smoked optical glass", (0.018, 0.029, 0.043, 1), roughness=0.045)
glass.use_raytrace_refraction = False
glass.surface_render_method = "BLENDED"
bs = glass.node_tree.nodes.get("Principled BSDF")
bs.inputs["Transmission Weight"].default_value = 0.12
bs.inputs["IOR"].default_value = 1.46
bs.inputs["Alpha"].default_value = 0.72
bs.inputs["Coat Weight"].default_value = 0.6
bs.inputs["Coat Roughness"].default_value = 0.065
bpy.ops.mesh.primitive_cube_add(size=2, location=(0, 0, -0.055))
slab = bpy.context.object
slab.name = "One continuous beveled glass score"
slab.dimensions = (W + 1.2, H + 0.7, 0.11)
bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
slab.data.materials.append(glass)
bevel = slab.modifiers.new("Polished optical edges", "BEVEL")
bevel.width = 0.025
bevel.segments = 5
slab.modifiers.new("Smooth bevel normals", "WEIGHTED_NORMAL")
for poly in slab.data.polygons:
    poly.use_smooth = True


def engrave_tile(index, tile):
    mat = material(f"White notation {index}", (0.83, 0.85, 0.87, 1),
                   emission=0.30, metallic=0.18, roughness=0.22)
    mat.surface_render_method = "DITHERED"
    graph = mat.node_tree
    nodes = graph.nodes
    texture = nodes.new("ShaderNodeTexImage")
    texture.location = (-700, 400)
    texture.image = bpy.data.images.load(str((source.parent / tile["image"]).resolve()))
    texture.interpolation = "Linear"
    texture.extension = "EXTEND"
    if score.get("image_mode", "black-on-white") == "black-on-white":
        invert = nodes.new("ShaderNodeInvert")
        invert.location = (-350, 400)
        graph.links.new(texture.outputs["Color"], invert.inputs["Color"])
        mask = invert.outputs["Color"]
    else:
        mask = texture.outputs["Alpha"]
    ink = nodes.get("Principled BSDF")
    ink.inputs["Emission Color"].default_value = (1, 1, 1, 1)
    clear = nodes.new("ShaderNodeBsdfTransparent")
    clear.location = (-50, 500)
    mix = nodes.new("ShaderNodeMixShader")
    mix.location = (350, 350)
    graph.links.new(mask, mix.inputs[0])
    graph.links.new(clear.outputs["BSDF"], mix.inputs[1])
    graph.links.new(ink.outputs["BSDF"], mix.inputs[2])
    output = nodes.get("Material Output")
    output.location = (600, 350)
    graph.links.new(mix.outputs["Shader"], output.inputs["Surface"])
    tw, th = tile["width_px"], tile["height_px"]
    x = (tile["x_px"] + tw / 2 - width / 2) * SCALE
    y = (height / 2 - tile["y_px"] - th / 2) * SCALE
    bpy.ops.mesh.primitive_plane_add(size=2, location=(x, y, 0.012))
    panel = bpy.context.object
    panel.name = f"Score tile {index}"
    panel.scale = (tw * SCALE / 2, th * SCALE / 2, 1)
    panel.data.materials.append(mat)
    return texture.image


images = [engrave_tile(i, tile) for i, tile in enumerate(score["tiles"], 1)]


def bake(block, path, values, axis=0):
    """Bulk-load one native channel. Linear interpolation avoids overshoot."""
    if not block.animation_data:
        block.animation_data_create()
    if not block.animation_data.action:
        block.animation_data.action = bpy.data.actions.new(block.name + " motion")
    curve = block.animation_data.action.fcurve_ensure_for_datablock(block, path, index=axis)
    points = curve.keyframe_points
    coords = array("f")
    for frame, value in enumerate(values, start=1):
        coords.extend((frame, value))
    if len(coords) != 2 * FRAMES:
        raise ValueError(f"Missing keys for {block.name}.{path}")
    points.add(FRAMES)
    points.foreach_set("co", coords)
    linear = bpy.types.Keyframe.bl_rna.properties["interpolation"].enum_items["LINEAR"].value
    points.foreach_set("interpolation", array("i", [linear]) * FRAMES)
    curve.update()


def bake_vectors(block, path, positions):
    for axis in range(3):
        bake(block, path, (p[axis] for p in positions), axis)


def light(name, kind, watts, size, color):
    data = bpy.data.lights.new(name, kind)
    data.energy = watts
    data.color = color[:3]
    if kind == "POINT":
        data.shadow_soft_size = size
        data.specular_factor = 0
        data.use_shadow = False
    else:
        data.shape = "DISK"
        data.size = size
    lamp = bpy.data.objects.new(name, data)
    bpy.context.collection.objects.link(lamp)
    return lamp


def trajectory(groups, times, rank, t):
    """Interpolate attacks of one hand. Avoid crossing long silent measures."""
    idx = bisect_right(times, t) - 1
    group = groups[max(0, idx)]
    a = pos(group[min(rank, len(group) - 1)])
    if idx < 0:
        return a, 0.0
    elapsed = t - times[idx]
    available = float(rank < len(group))
    duration = max(e["duration"] for e in group)
    if idx == len(groups) - 1:
        fade = max(0, 1 - max(0, elapsed - min(duration, 0.55)) / 0.15)
        return a, available * fade
    gap = times[idx + 1] - times[idx]
    other = groups[idx + 1]
    b = pos(other[min(rank, len(other) - 1)])
    if gap - duration > 0.4 or abs(b.x - a.x) > 5.0:
        hold = min(duration, gap * 0.35, 0.55)
        fade = max(0, 1 - max(0, elapsed - hold) / min(0.15, gap * 0.2))
        # Move the collapsed trail across the silent gap at zero radius.
        travel = min(1, max(0, (elapsed / gap - 0.55) / 0.25))
        return a.lerp(b, travel), available * fade
    flight = min(1, max(0, (elapsed / gap - 0.06) / 0.94))
    p = a.lerp(b, flight)
    arc = 0.20 + min(0.85, gap * 0.8) + min(0.15, abs(a.y - b.y) * 0.25)
    p.z += 4 * arc * A.hop_scale * flight * (1 - flight)
    return p, (1 - flight) * available + flight * (rank < len(other))


def animate_hand(hand, color):
    chords = defaultdict(list)
    for e in events:
        if e["voice"] == hand:
            chords[e["time"]].append(e)
    if not chords:
        return
    times = sorted(chords)
    groups = [sorted(chords[t], key=lambda e: -e["midi"]) for t in times]
    bead_mat = material(f"{hand} luminous bead", color, 2.8, 0.30, 0.14)
    glow = (1, 0.57, 0.14, 1) if hand == "right" else (0.16, 0.57, 1, 1)
    tail_mat = material(f"{hand} light ribbon", glow, 4.5, 0.1, 0.2)
    for rank in range(min(4, max(map(len, groups)))):
        ball = sphere(f"{hand} bead {rank + 1}", bead_mat)
        curve = trail(f"{hand} trail {rank + 1}", tail_mat)
        heads = [trajectory(groups, times, rank, t) for t in TIMES]
        positions = [p for p, _ in heads]
        bake_vectors(ball, "location", positions)
        for axis in range(3):
            bake(ball, "scale", (RADIUS * size for _, size in heads), axis)
        for i, (p, size) in enumerate(heads):
            if size > 0:
                visible[i].append(p)
        if rank == 0:
            surface = light(f"{hand} surface glow", "POINT", 90, RADIUS * 0.8, color)
            bake_vectors(surface, "location", positions)
            bake(surface.data, "energy", (90 * size for _, size in heads))
            landing = light(f"{hand} landing afterglow", "POINT", 30, 0.18, color)
            indices = [bisect_right(times, t) - 1 for t in TIMES]
            spots = [pos(groups[max(0, i)][0]) for i in indices]
            for spot in spots:
                spot.z = 0.2
            bake_vectors(landing, "location", spots)
            bake(landing.data, "energy", (
                30 * math.exp(-(t - times[i]) / 0.33) if i >= 0 else 0
                for t, i in zip(TIMES, indices)
            ))
        for j in range(TRAIL_POINTS):
            u = j / (TRAIL_POINTS - 1)
            samples = [trajectory(groups, times, rank, t - u * TRAIL_SECONDS) for t in TIMES]
            path = f"splines[0].points[{j}]"
            bake_vectors(curve, path + ".co", [p for p, _ in samples])
            bake(curve, path + ".radius", (size * (1 - u) ** 1.2 for _, size in samples))


visible = [[] for _ in TIMES]
for voice, tint in COLORS.items():
    animate_hand(voice, tint)


def tracking_path():
    """Follow a smoothed monotone score position, independent of vertical hops."""
    groups = defaultdict(list)
    for e in events:
        groups[e["time"]].append(pos(e).x)
    times = sorted(groups)
    xs = []
    for t in times:
        mean = sum(groups[t]) / len(groups[t])
        xs.append(max(mean, xs[-1]) if xs else mean)

    def sample(t):
        i = bisect_right(times, t) - 1
        if i < 0:
            return xs[0]
        if i == len(xs) - 1:
            return xs[i]
        u = (t - times[i]) / (times[i + 1] - times[i])
        return xs[i] + (xs[i + 1] - xs[i]) * u

    kernel = [(i / 24, math.exp(-0.5 * (i / 6) ** 2)) for i in range(-18, 19)]
    total = sum(weight for _, weight in kernel)
    return [sum(sample(t + A.look_ahead + dt) * weight for dt, weight in kernel) / total
            for t in TIMES]


centers = tracking_path()
bpy.ops.object.empty_add(type="PLAIN_AXES")
focus = bpy.context.object
focus.name = "Music focus - monotonic tracking"
focus.location = (0, 0, 0.12)
bake(focus, "location", centers)
bpy.ops.object.camera_add()
camera = bpy.context.object
camera.name = "Low perspective tracking camera"
camera.data.type = "PERSP"
camera.data.lens = 50
camera.data.sensor_fit = "HORIZONTAL"
camera.data.dof.use_dof = True
camera.data.dof.focus_object = focus
camera.data.dof.aperture_fstop = 0.35
S.camera = camera

# Fit every active sphere with one fixed lens, inclination and camera distance.
# Work in camera coordinates about the moving aim point. A sphere lies inside
# a frustum plane iff its signed distance from that plane exceeds its radius.
elevation, yaw = map(math.radians, (35, 32))
back = Vector((-math.cos(elevation) * math.sin(yaw),
               -math.cos(elevation) * math.cos(yaw), math.sin(elevation)))
rotation = (-back).to_track_quat("-Z", "Y")
camera.rotation_euler = rotation.to_euler()
local = rotation.inverted()
tan_x = camera.data.sensor_width / (2 * camera.data.lens)
distance = A.view_width / (2 * tan_x)
slopes = (0.84 * tan_x, 0.84 * tan_x * A.height / A.width)
for x, frame in zip(centers, visible):
    for p in frame:
        q = local @ (p - Vector((x, 0, 0.28)))
        for axis, slope in enumerate(slopes):
            bound = (abs(q[axis]) + RADIUS * math.hypot(1, slope)) / slope
            distance = max(distance, q.z + bound)
offset = back * distance
camera.location = (0, offset.y, 0.28 + offset.z)
camera.data.clip_end = max(1000, W + 2 * distance)
bake(camera, "location", (x + offset.x for x in centers))
S["effective_view_width"] = 2 * distance * tan_x

key = light("Soft grazing key", "AREA", 650, 8, (0.77, 0.84, 1))
rim = light("Subtle warm rim", "AREA", 20, 10, (1, 0.75, 0.46))
edge = light("Silver-blue reflection strip", "AREA", 30, 7, (0.72, 0.87, 1))
edge.data.shape = "RECTANGLE"
edge.data.size_y = 0.04
for lamp, dx, y, z in ((key, -1, -3, 7), (rim, 5, 4, 5), (edge, 3, 1, 3.5)):
    lamp.location = (0, y, z)
    bake(lamp, "location", (x + dx for x in centers))

tree = bpy.data.node_groups.new("Glass score glow", "CompositorNodeTree")
S.compositing_node_group = tree
layers = tree.nodes.new("CompositorNodeRLayers")
layers.location = (-350, 0)
glare = tree.nodes.new("CompositorNodeGlare")
glare.inputs["Type"].default_value = "Fog Glow"
glare.inputs["Quality"].default_value = "Medium"
glare.inputs["Threshold"].default_value = 1.2
glare.inputs["Size"].default_value = 0.3
tree.interface.new_socket(name="Image", in_out="OUTPUT", socket_type="NodeSocketColor")
out = tree.nodes.new("NodeGroupOutput")
out.location = (350, 0)
tree.links.new(layers.outputs["Image"], glare.inputs["Image"])
tree.links.new(glare.outputs["Image"], out.inputs["Image"])

if A.audio:
    editor = S.sequence_editor_create()
    strip = editor.strips.new_sound("Performance", str(A.audio.resolve()), channel=1, frame_start=1)

bpy.ops.file.pack_all()
for index, image in enumerate(images, 1):
    if not image.packed_file:
        raise RuntimeError(f"Failed to pack image {index}")
    path = f"//assets/score-{index:04d}.png"
    for packed in image.packed_files:
        packed.filepath = path
    image.filepath_raw = path
if A.audio:
    if not strip.sound.packed_file:
        raise RuntimeError("Failed to pack audio")
    strip.sound.filepath = "//assets/performance" + A.audio.suffix

bpy.ops.object.select_all(action="DESELECT")
bpy.context.view_layer.objects.active = None
S.frame_set(1)
configure_preview(S)
A.output_dir.mkdir(parents=True, exist_ok=True)
output = A.output_dir.resolve() / "score.blend"
bpy.ops.wm.save_as_mainfile(filepath=str(output), compress=True, relative_remap=False)
print(f"Saved {output} ({FRAMES} frames, {len(images)} tiles, field width {2*distance*tan_x:.2f})")
