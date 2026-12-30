# SPDX-License-Identifier: GPL-3.0-or-later
"""Contact sheet on the client side so Blender needs no external packages."""

import io
import json
from mcp.server.fastmcp import Image
from PIL import Image as Raster, ImageDraw


def preview(client, filename, size, view, engine, timeout):
    # Only consume the random file we requested, never arbitrary returned paths.
    result = client.call(
        "capture", dict(filename=filename, size=size, view=view, engine=engine), timeout=timeout
    )
    if result["file"] != filename:
        raise ValueError("Unexpected preview filename")
    path = client.image_path(filename)
    try:
        return Image(data=path.read_bytes(), format="png")
    finally:
        path.unlink(missing_ok=True)


def sheet(client, frames):
    paths = [client.image_path(f["file"]) for f in frames]
    if not all(p.name.startswith("review-") for p in paths):
        raise ValueError("Unexpected preview")
    try:
        n = sum(not f["detail"] for f in frames)
        cols = min(3, n) if n != 4 else 2
        size = frames[0]["size"]
        canvas = Raster.new("RGB", (cols * size, ((n + cols - 1) // cols) * (size + 24)), (36, 40, 48))
        draw = ImageDraw.Draw(canvas)
        images = []
        for i, (f, p) in enumerate(zip(frames, paths, strict=True)):
            if f["detail"]:
                images.append(Image(data=p.read_bytes(), format="png"))
                continue
            x = (i % cols) * size
            y = (i // cols) * (size + 24)
            draw.text((x + 7, y + 5), f["view"].upper(), fill="white")
            with Raster.open(p) as img:
                rgba = img.convert("RGBA")
                canvas.paste(rgba, (x, y + 24), rgba.getchannel("A"))
        buf = io.BytesIO()
        canvas.save(buf, format="PNG")
        return [
            json.dumps([{k: v for k, v in f.items() if k != "file"} for f in frames], ensure_ascii=False),
            Image(data=buf.getvalue(), format="png"),
            *images,
        ]
    finally:
        for p in paths:
            p.unlink(missing_ok=True)
