"""Read-only checks for a generated Glass Score scene, run in Blender 5.

blender -b --factory-startup --disable-autoexec score.blend \
    --python-exit-code 1 -P verify.py -- --report check.json

Checks the saved preview, packed assets and every integer frame. No rendering
or playback is needed. The report uses bottom-left normalized screen coordinates.
"""

import argparse
import json
import math
from pathlib import Path
import re
import sys

import bpy


def sphere_interval(axis, depth, radius, low, high):
    """Extrema of a projected sphere, including off-axis perspective.

    The two rays tangent to the sphere's cross-section have slopes m where
    (axis - m * depth)^2 = radius^2 * (1 + m^2).
    """
    denom = depth * depth - radius * radius
    middle = axis * depth / denom
    spread = radius * math.sqrt(denom + axis * axis) / denom
    return ((middle - spread - low) / (high - low),
            (middle + spread - low) / (high - low))


def check_setup(scene, errors):
    screen = bpy.context.screen
    views = [a.spaces.active for a in screen.areas if a.type == "VIEW_3D"] if screen else []
    preview = bool(views) and all(
        v.camera == scene.camera and v.region_3d.view_perspective == "CAMERA"
        and not v.lock_camera and not v.use_local_camera and not v.local_view
        and math.hypot(*v.region_3d.view_camera_offset) < 1e-5
        for v in views
    )
    if not preview:
        errors.append("Active workspace must open in the centered scene camera view.")
    camera = scene.camera
    focus = camera.data.dof.focus_object if camera and camera.type == "CAMERA" else None
    protected = bool(views and focus) and all(
        v.region_3d.lock_rotation and v.lock_object == focus for v in views
    ) and all((*camera.lock_location, *camera.lock_rotation, *camera.lock_scale))
    if not protected:
        errors.append("Restore the preview rotation lock, tracking target and camera locks.")
    if scene.render.use_border:
        errors.append("Turn off border rendering for full-frame checks.")
    if any(m.camera and m.camera != scene.camera for m in scene.timeline_markers):
        errors.append("Unexpected camera switch in timeline markers.")

    images = [i for i in bpy.data.images if i.source not in {"GENERATED", "VIEWER"}]
    sounds = list(bpy.data.sounds)
    if not images or not all(i.packed_file for i in images):
        errors.append("Missing or unpacked score textures.")
    if not all(s.packed_file for s in sounds):
        errors.append("Unpacked audio.")
    if bpy.data.libraries or bpy.data.movieclips:
        errors.append("Unexpected linked library or movie clip.")
    if bpy.app.autoexec_fail or any(t.use_module for t in bpy.data.texts):
        errors.append("Unexpected script dependency.")
    if any(ad and ad.drivers for ad in
           (getattr(obj, "animation_data", None) for obj in bpy.data.user_map())):
        errors.append("Expected baked animation without drivers.")
    return {
        "camera_preview": preview,
        "preview_protected": protected,
        "packed_images": sum(bool(i.packed_file) for i in images),
        "packed_sounds": sum(bool(s.packed_file) for s in sounds),
    }


def check_motion(scene, camera, beads, errors):
    if not camera or camera.type != "CAMERA" or camera.data.type != "PERSP":
        errors.append("Missing perspective camera.")
        return {}
    if not beads:
        errors.append("No bead objects found.")
        return {}
    reference = None
    last_x = last_step = None
    peak_step = peak_change = max_drift = 0.0
    left = bottom = math.inf
    right = top = -math.inf
    samples = backwards = clipped = hidden = 0
    first_clip = None
    for frame in range(scene.frame_start, scene.frame_end + 1):
        scene.frame_set(frame)
        if scene.camera != camera:
            errors.append(f"Camera changed at frame {frame}.")
            return {}
        world = camera.matrix_world.normalized()
        x, y, z = world.translation
        corners = camera.data.view_frame(scene=scene)
        xs = [-p.x / p.z for p in corners]
        ys = [-p.y / p.z for p in corners]
        frustum = (min(xs), max(xs), min(ys), max(ys))
        fixed = (y, z, *frustum, *(v for row in world.to_3x3() for v in row))
        if reference is None:
            reference = fixed
        max_drift = max(max_drift, max(abs(a - b) for a, b in zip(fixed, reference)))
        if last_x is not None:
            step = x - last_x
            backwards += int(step < -1e-5)
            peak_step = max(peak_step, abs(step))
            if last_step is not None:
                peak_change = max(peak_change, abs(step - last_step))
            last_step = step
        last_x = x
        view = world.inverted()
        for bead in beads:
            # Glass Score uses unit spheres. The largest scale is conservative
            # if a user subsequently stretches a bead along one axis.
            radius = max(abs(s) for s in bead.matrix_world.to_scale())
            if radius < 1e-7 or bead.hide_render:
                continue
            samples += 1
            hidden += int(not bead.visible_get())
            u, v, w = view @ bead.matrix_world.translation
            depth = -w
            outside = (depth - radius <= camera.data.clip_start or
                       depth + radius >= camera.data.clip_end)
            if not outside:
                a, b = sphere_interval(u, depth, radius, *frustum[:2])
                c, d = sphere_interval(v, depth, radius, *frustum[2:])
                left, bottom = min(left, a), min(bottom, c)
                right, top = max(right, b), max(top, d)
                outside = not (0 <= a <= b <= 1 and 0 <= c <= d <= 1)
            if outside:
                clipped += 1
                if first_clip is None:
                    first_clip = {"object": bead.name, "frame": frame}
    if not samples:
        errors.append("No visible beads on timeline.")
    if hidden:
        errors.append(f"{hidden} rendered bead samples hidden in the viewport.")
    if clipped:
        errors.append(f"{clipped} clipped bead samples. First at frame {first_clip['frame']}.")
    if backwards:
        errors.append(f"Camera moved backwards on {backwards} frames.")
    if max_drift > 1e-4:
        errors.append("Camera height, lateral offset, orientation or field of view changed.")
    return {
        "frames": scene.frame_end - scene.frame_start + 1,
        "visible_bead_samples": samples,
        "hidden_in_viewport": hidden,
        "clipped_samples": clipped,
        "first_clip": first_clip,
        "bounds_xyxy": [left, bottom, right, top] if math.isfinite(left) else None,
        "backwards_frames": backwards,
        "peak_x_step": peak_step,
        "peak_x_step_change": peak_change,
        "max_fixed_parameter_drift": max_drift,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path)
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else [])
    scene = bpy.context.scene
    beads = [b for b in scene.objects if re.fullmatch(r"(left|right) bead \d+", b.name)]
    errors = []
    report = check_setup(scene, errors)
    report.update(check_motion(scene, scene.camera, beads, errors))
    report.update(ok=not errors, errors=errors)
    result = json.dumps(report, indent=2, allow_nan=False)
    print(result, flush=True)
    if args.report:
        if args.report.suffix.lower() != ".json":
            parser.error("--report must be a .json path")
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(result + "\n", encoding="utf-8")
    if errors:
        raise RuntimeError("Glass Score validation failed.")


if __name__ == "__main__":
    main()
