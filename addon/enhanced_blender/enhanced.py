# SPDX-License-Identifier: GPL-3.0-or-later
# Adapted 2026-12-26 from Siddharth Ahuja © 2025, addon.py pick_viewport_object.
# Use the current active camera, only surface hits, and no private file paths.
import bpy
import math


def pick_camera(x, y):
    from mathutils import Vector
    if not all(type(t) in (float, int) and math.isfinite(t) and 0 <= t <= 1 for t in (x,y)):
        raise ValueError("Expected normalized x,y")
    scene = bpy.context.scene
    graph = bpy.context.evaluated_depsgraph_get()
    cam = scene.camera
    if not cam or cam.data.type not in {"PERSP","ORTHO"} or scene.render.use_border:
        raise ValueError("Need a perspective or orthographic camera without render border")
    cam = cam.evaluated_get(graph)
    r = scene.render
    projection = cam.calc_matrix_camera(graph, x=r.resolution_x, y=r.resolution_y,
        scale_x=r.pixel_aspect_x, scale_y=r.pixel_aspect_y) @ cam.matrix_world.normalized().inverted()
    unproject = projection.inverted()
    ndc_x, ndc_y = 2.0 * x - 1.0, 1.0 - 2.0 * y

    def at_depth(z):
        p = unproject @ Vector((ndc_x, ndc_y, z, 1.0))
        return p.xyz / p.w

    origin = at_depth(-1.0)
    ray = at_depth(1.0) - origin
    hit, _, _, _, obj, _ = scene.ray_cast(graph, origin, ray.normalized(), distance=ray.length)
    return {"object": obj.original.name if hit and obj else None, "camera":cam.name}
