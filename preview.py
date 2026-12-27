"""Configure a native tracking viewport. No startup scripts or timers needed."""

import math

import bpy


def configure_preview(scene, *, name="Follow", edit_name="Edit"):
    """Set up the active layout as a preview, leaving Modeling free for editing."""
    camera = scene.camera
    if camera is None or camera.type != "CAMERA":
        raise ValueError("A scene camera is required")
    focus = camera.data.dof.focus_object
    if focus is None:
        raise ValueError("The moving focus target is required")
    camera.data.show_passepartout = True
    camera.data.passepartout_alpha = 1.0
    # Prevent an accidental G / R / S from changing the actual shot.
    for channel in ("lock_location", "lock_rotation", "lock_scale"):
        setattr(camera, channel, (True, True, True))
    scene.sync_mode = "AUDIO_SYNC" if scene.sequence_editor and bpy.data.sounds else "FRAME_DROP"
    current = bpy.context.workspace
    current.name = name
    rotation = camera.matrix_world.to_quaternion()
    distance = (camera.matrix_world.translation - focus.matrix_world.translation).length
    for workspace in bpy.data.workspaces:
        preview = workspace == current
        edit = not preview and any(sc.name == "Modeling" for sc in workspace.screens)
        if edit:
            workspace.name = edit_name
        for screen in workspace.screens:
            for area in screen.areas:
                if area.type != "VIEW_3D":
                    continue
                space = area.spaces.active
                if not (preview or edit):
                    if space.region_3d.view_perspective == "CAMERA" and not space.use_local_camera:
                        space.camera = camera
                    continue
                space.use_local_camera = False
                space.camera = camera
                # Camera to View would move the shot when navigating. Keep it off.
                space.lock_camera = False
                space.lock_cursor = False
                space.lock_object = focus if preview else None
                space.lens = camera.data.lens
                space.clip_end = camera.data.clip_end
                space.overlay.show_overlays = False
                space.show_gizmo = not preview
                space.shading.type = "MATERIAL"
                space.shading.use_scene_lights = True
                space.shading.use_scene_world = True
                view = space.region_3d
                view.view_location = focus.matrix_world.translation
                view.view_rotation = rotation
                view.view_distance = distance
                view.view_camera_offset = (0.0, 0.0)
                # Fit the 16:9 camera gate to the current area, including wide layouts.
                aspect = (scene.render.resolution_x * scene.render.pixel_aspect_x /
                          (scene.render.resolution_y * scene.render.pixel_aspect_y))
                fill = min(1.0, aspect * max(area.height - 52, 1) / max(area.width, 1))
                view.view_camera_zoom = max(-20.0, 50 * (2 * math.sqrt(0.91 * fill) - math.sqrt(2)))
                view.view_perspective = "CAMERA"
                # Do this last. The free editing workspace has independent navigation.
                view.lock_rotation = preview
    scene["preview_workspace"] = name
    scene["edit_workspace"] = edit_name
