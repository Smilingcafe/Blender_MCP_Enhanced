"""Regressions for large scene diffs, captures, and local edit sessions."""

import asyncio
import json
import os
import sys
from pathlib import Path

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


def test_full_scope_and_replay(blender):
    root = Path(blender.info["output_dir"])
    env = {**os.environ, "BME_CONNECTION": str(root.parent / "connection.json")}
    env.pop("BME_STRUCTURED_OUTPUT", None)

    async def main():
        server = StdioServerParameters(command=sys.executable, args=["-m", "bme_mcp.server"], env=env)
        async with stdio_client(server) as streams, ClientSession(*streams) as c:
            await c.initialize()

            async def call(method, **params):
                r = await c.call_tool(method, params)
                assert not r.isError, r.content
                assert r.structuredContent is None
                assert len(r.content) == 1
                return json.loads(r.content[0].text)

            names = [f"部件_{i:03d}" for i in range(1, 101)]
            steps = [
                dict(op="primitive", name="Seed100", kind="cube"),
                dict(op="array", name="Seed100", prefix="部件", offset=[1, 0, 0], count=100),
            ]
            assert (await call("execute", steps=steps))["ok"]
            baseline = await call("diff", names=names)
            assert len(baseline["changed"]) == 100 and baseline["missing"] == []
            edit = dict(op="transform", name=names[-1], location=[5, 6, 7])
            assert (await call("execute", steps=[edit]))["ok"]
            delta = await call("diff", names=names[::-1], since=baseline["token"])
            assert [o["name"] for o in delta["changed"]] == [names[-1]]
            assert (await c.call_tool("diff", dict(names=names, geometry=True, since=delta["token"]))).isError
            focus = [names[-1]]
            snap = await call("diff", names=focus, geometry=True)
            src = """def build(params):
    obj = bpy.data.objects[params['name']]
    obj.data.vertices[0].co.z += .0002
    obj.data.update()
    return obj.data.vertices[0].co.z"""
            await call("recipe", action="put", name="MoveOne", source=src)
            args = dict(action="call", name="MoveOne", params={"name": names[-1]}, request_id="move-once")
            first = await call("recipe", **args)
            assert first["cache_hit"] and first == await call("recipe", **args, timeout=90)
            assert not (await call("diff", names=names, since=delta["token"]))["changed"]
            changed = await call("diff", names=focus, since=snap["token"], geometry=True)
            assert len(changed["changed"]) == 1
            before, after = (x["changed"][0]["geometry"] for x in [snap, changed])
            assert before["vertices"] == after["vertices"] and before["digest"] != after["digest"]
            args = dict(action="checkpoint", label="single save", request_id="one-version")
            a = await call("history", **args)
            assert a == await call("history", **args)
            assert (await call("history", action="usage"))["snapshots_bytes"] > 0

    asyncio.run(main())


def test_capture_respects_scene_and_budget(blender):
    def run(code):
        r = blender.call("execute", dict(steps=[dict(op="python", code=code)]))
        assert r["ok"], r
        return r["results"][0]["result"].get("value")

    assert blender.call(
        "execute", dict(steps=[dict(op="camera", name="SceneCam", location=[4, -4, 4], target=[0, 0, 0])])
    )["ok"]
    query = """s=bpy.context.scene
r=s.render
f=r.image_settings
result=[r.engine,s.cycles.samples,s.cycles.use_denoising,r.filepath,r.resolution_x,r.resolution_y,r.resolution_percentage,f.file_format,f.color_mode,f.color_depth]"""
    run("""s=bpy.context.scene
s.render.engine='CYCLES'
s.cycles.samples=2
s.render.image_settings.file_format='OPEN_EXR'
s.render.image_settings.color_depth='32'""")
    before = run(query)
    info = blender.call("capture", dict(filename="current.png", engine="SCENE", size=64))
    assert info["samples"] == 2 and info["engine"] == "CYCLES"
    assert blender.image_path(info["file"]).stat().st_size == info["bytes"]
    assert run(query) == before
    with pytest.raises(RuntimeError):
        blender.call("capture", dict(filename="bad.png", engine="BAD_ENGINE"))
    assert run(query) == before
    assert not blender.image_path("bad.png").exists()


def test_unicode_and_hot_reload(blender):
    def r(action, **args):
        return blender.call("recipe", dict(name="Utf8", action=action, **args))

    first = r("put", source="def build(params):\n    return 1")
    path = Path(blender.info["output_dir"]) / "recipes/Utf8.py"
    # A BOM and a same-size edit with the same timestamp must not mask changes.
    path.write_text("def build(params):\n    return 2", encoding="utf-8-sig")
    assert r("call")["value"] == 2
    stat = path.stat()
    path.write_text("def build(params):\n    return 3", encoding="utf-8-sig")
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    out = r("call")
    assert out["value"] == 3 and not out["cache_hit"]
    assert r("call")["cache_hit"]
    path.write_bytes(b"x" * 131073)
    with pytest.raises(RuntimeError, match="128 KiB"):
        r("get")
    assert r("call", revision=first["revision"])["value"] == 1
    path.unlink()
    text = "#" + "色" * 43000 + "\ndef build(params):\n    print('色'*2100)\n    return 7"
    r("put", source=text)
    response = r("call")
    assert response["stdout_truncated"] and len(response["stdout"]) == 2000
    assert response["value"] == 7


def test_cancelled_export_can_be_retried(blender):
    root = Path(blender.info["output_dir"])
    # Blender will reject rendering without any camera.
    result = blender.call(
        "execute",
        dict(
            steps=[
                dict(op="python", code="bpy.context.scene.camera = None"),
                dict(op="render", filename="emptyjob.png"),
            ]
        ),
    )
    assert not result["ok"] and not (root / "emptyjob.png.render").exists()


def test_corrupt_resume_no_partial_import(blender):
    root = Path(blender.info["output_dir"]) / "history"
    current = blender.call("history", dict(action="checkpoint"))
    folder = root / ("a" * 32)
    folder.mkdir()
    (folder / "state.json").write_text("{}")
    (folder / ("e" * 32 + ".json")).write_text("{}")
    before = set(root.iterdir())
    with pytest.raises(RuntimeError):
        blender.call("history", dict(action="resume", session=folder.name, confirm=True))
    assert before == set(root.iterdir())
    assert blender.call("history")["head"] == current["head"]
