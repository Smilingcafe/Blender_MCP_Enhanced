# SPDX-License-Identifier: GPL-3.0-or-later
"""Fit orthographic geometry reviews without touching the production camera."""

import math
import uuid
import bpy
from mathutils import Vector, Quaternion

DIRECTIONS = {
    "front": (0, -1, 0),
    "right": (1, 0, 0),
    "left": (-1, 0, 0),
    "back": (0, 1, 0),
    "top": (0, 0, 1),
    "bottom": (0, 0, -1),
    "iso": (1, -1, 0.72),
}
TYPES = {"MESH", "CURVE", "SURFACE", "FONT", "META"}


def objects(names):
    if (
        not isinstance(names, list)
        or not 1 <= len(names) <= 100
        or not all(isinstance(n, str) for n in names)
    ):
        raise ValueError("Specify 1..100 geometry names")
    graph = bpy.context.evaluated_depsgraph_get()
    result = {}
    for name in dict.fromkeys(names):
        obj = bpy.context.scene.objects.get(name)
        if not obj or obj.type not in TYPES or not obj.visible_get():
            raise ValueError("Need visible mesh/curve/surface/font/meta: " + name)
        result[name] = obj.evaluated_get(graph)
    return result


def bounds(objs):
    points = [o.matrix_world @ Vector(corner) for o in objs for corner in o.bound_box]
    low = Vector(map(min, zip(*points, strict=True)))
    high = Vector(map(max, zip(*points, strict=True)))
    return points, (low + high) / 2, high - low


def fit(points, center, direction, padding):
    rot = (-Vector(DIRECTIONS[direction])).to_track_quat("-Z", "Y")
    local = [rot.inverted() @ (p - center) for p in points]
    half = max(max(abs(p.x), abs(p.y)) for p in local)
    return rot, max(half * 2, 1e-5) * (1 + padding * 2)


def review(engine, names, views=None, detail=None, size=448, hd=1280, padding=0.08):
    if "render" not in engine.permissions:
        raise PermissionError("Enable render")
    if type(size) is not int or type(hd) is not int or not 128 <= size <= 1024 or not 256 <= hd <= 3072:
        raise ValueError("size 128..1024 and hd 256..3072")
    if not 0 <= padding <= 0.5:
        raise ValueError("padding 0..0.5")
    selected = objects(names)
    points, center, dims = bounds(selected.values())
    if views is None:
        # Prefer the two faces with largest projected area and a three-quarter view.
        faces = ["right", "front", "top"]
        order = sorted(range(3), key=lambda i: (dims[i], i != 1))
        views = [faces[i] for i in order[:2]] + ["iso"]
    if not isinstance(views, list) or not 1 <= len(views) <= 6 or any(v not in DIRECTIONS for v in views):
        raise ValueError("Choose 1..6 named views")
    views = list(dict.fromkeys(views))
    if detail == ["@auto"]:
        # Spend a second render only on nonzero, poorly resolved components.
        candidates = {name: bounds([obj])[2].length for name, obj in selected.items()}
        candidates = {k: v for k, v in candidates.items() if 1e-6 < v < dims.length * min(0.3, 96 / size)}
        detail = [min(candidates, key=candidates.get)] if candidates else None
    if detail == ["@smallest"]:
        detail = [min(selected, key=lambda n: bounds([selected[n]])[2].length)]
    if detail is not None and (
        not isinstance(detail, list) or not detail or not set(detail) <= selected.keys()
    ):
        raise ValueError("Detail must be a nonempty subset of names")
    jobs = [(v, None, size) for v in views]
    if detail:
        jobs.append(("iso", detail, hd))
    graph = bpy.context.evaluated_depsgraph_get()
    scene = bpy.data.scenes.new("BME review")
    meshes = []
    temp = []
    camera = None
    paths = []
    try:
        scene.render.engine = "BLENDER_WORKBENCH"
        display = scene.display.shading
        display.light = "STUDIO"
        display.color_type = "MATERIAL"
        display.show_cavity = True
        display.cavity_type = "WORLD"
        scene.render.film_transparent = True
        scene.render.image_settings.file_format = "PNG"
        scene.render.image_settings.color_mode = "RGBA"
        scene.render.resolution_percentage = 100
        camera = bpy.data.cameras.new("BME ortho")
        camera.type = "ORTHO"
        cam = bpy.data.objects.new("BME review camera", camera)
        temp.append(cam)
        scene.collection.objects.link(cam)
        scene.camera = cam
        proxies = {}
        for name, o in selected.items():
            mesh = bpy.data.meshes.new_from_object(o, depsgraph=graph)
            meshes.append(mesh)
            proxy = bpy.data.objects.new("BME " + name, mesh)
            temp.append(proxy)
            scene.collection.objects.link(proxy)
            proxy.matrix_world = o.matrix_world.copy()
            proxies[name] = proxy
        frames = []
        for view, focus, res in jobs:
            if focus:
                points, center, dims = bounds([selected[n] for n in focus])
                for n, o in proxies.items():
                    o.hide_render = n not in focus
            rot, scale = fit(points, center, view, padding)
            distance = max(dims.length * 2, 0.1)
            cam.location = center + rot @ Vector((0, 0, distance))
            cam.rotation_mode = "QUATERNION"
            cam.rotation_quaternion = rot
            camera.ortho_scale = scale
            camera.clip_start = 0.0001
            camera.clip_end = distance * 3
            scene.render.resolution_x = scene.render.resolution_y = res
            path = engine.output_dir / ("review-" + uuid.uuid4().hex + ".png")
            paths.append(path)
            scene.render.filepath = str(path)
            if (
                "FINISHED" not in bpy.ops.render.render(scene=scene.name, write_still=True)
                or not path.exists()
            ):
                raise RuntimeError("Review render failed")
            frames.append(dict(view=view, file=path.name, detail=focus, size=res, span=scale))
        return {"frames": frames}
    except Exception:
        for path in paths:
            path.unlink(missing_ok=True)
        raise
    finally:
        for o in temp:
            bpy.data.objects.remove(o, do_unlink=True)
        bpy.data.scenes.remove(scene)
        for mesh in meshes:
            if not mesh.users:
                bpy.data.meshes.remove(mesh)
        if camera and not camera.users:
            bpy.data.cameras.remove(camera)


def viewport(engine, names=None, view="", yaw=0, pitch=0, zoom=1, shading=""):
    if "render" not in engine.permissions:
        raise PermissionError("Enable render")
    if bpy.context.screen is None:
        raise RuntimeError("Needs a Blender screen; use review instead")
    area = next((a for a in bpy.context.screen.areas if a.type == "VIEW_3D"), None)
    if not area:
        raise ValueError("Open a 3D viewport")
    if view and view not in DIRECTIONS or shading not in {"", "SOLID", "MATERIAL", "WIREFRAME"}:
        raise ValueError("Unsupported view or shading")
    if not (0.05 <= zoom <= 20 and abs(yaw) <= 360 and abs(pitch) <= 360):
        raise ValueError("Invalid navigation range")
    space = area.spaces.active
    rv = space.region_3d
    if not rv or rv.lock_rotation:
        raise ValueError("Need unlocked viewport")
    if names:
        _, center, dims = bounds(objects(names).values())
        rv.view_location = center
        rv.view_distance = max(0.001, dims.length * 1.6)
    if view or names or yaw or pitch or zoom != 1:
        rv.view_perspective = "ORTHO"
        q = (-Vector(DIRECTIONS[view])).to_track_quat("-Z", "Y") if view else rv.view_rotation.copy()
        rv.view_rotation = (
            Quaternion((0, 0, 1), math.radians(yaw)) @ q @ Quaternion((1, 0, 0), math.radians(pitch))
        )
        rv.view_distance /= zoom
    if shading:
        space.shading.type = shading
    if not bpy.app.background:
        rv.update()
        area.tag_redraw()
    return dict(
        interactive=not bpy.app.background,
        rotation=list(rv.view_rotation),
        center=list(rv.view_location),
        distance=rv.view_distance,
        shading=space.shading.type,
    )
