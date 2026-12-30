import asyncio
import base64
import io
import json
import os
import sys
from pathlib import Path
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from PIL import Image


def test_stdio_flow(blender, monkeypatch, tmp_path):
    monkeypatch.setenv("BME_CONNECTION", str(Path(blender.info["output_dir"]).parent / "connection.json"))

    async def run():
        params = StdioServerParameters(
            command=sys.executable, args=["-m", "bme_mcp.server"], env=dict(os.environ)
        )
        async with stdio_client(params) as (reader, writer):
            async with ClientSession(reader, writer) as c:
                await c.initialize()

                async def call(tool, **kw):
                    r = await c.call_tool(tool, kw)
                    assert not r.isError, r.content
                    return json.loads(r.content[0].text)

                assert "history" in {t.name for t in (await c.list_tools()).tools}
                await call("history", action="checkpoint", label="start")
                await call(
                    "recipe",
                    action="put",
                    name="ring",
                    source="def build(params):\n    bpy.ops.mesh.primitive_torus_add()\n    bpy.context.object.name='Ring'",
                )
                result = await call("execute", steps=[{"op": "recipe", "name": "ring"}], guarded=True)
                assert result["ok"], result
                result = await c.call_tool("review", dict(names=["Ring"], detail=["Ring"], size=192, hd=1024))
                assert not result.isError, result.content
                assert [b.type for b in result.content] == ["text", "image", "image"]
                for i, sz in [(1, (576, 216)), (2, (1024, 1024))]:
                    raw = base64.b64decode(result.content[i].data)
                    assert Image.open(io.BytesIO(raw)).size == sz
                    (tmp_path / f"image{i}.png").write_bytes(raw)
                await call("history", action="undo", confirm=True)
                assert (await call("inspect", names=["Ring"]))["total"] == 0
                await call("history", action="redo", confirm=True)
                assert (await call("inspect", names=["Ring"]))["total"] == 1

    asyncio.run(run())
