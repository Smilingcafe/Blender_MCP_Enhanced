# SPDX-License-Identifier: GPL-3.0-or-later
from collections import OrderedDict
from threading import Lock
import os
import hashlib
import uuid
import json
from .client import Client


def call_json(method, arguments):
    timeout = arguments.pop("timeout")
    request_id = arguments.pop("request_id")
    result = Client().call(method, arguments, request_id=request_id, timeout=timeout)
    return json.dumps(result, ensure_ascii=False, separators=(",", ":"))


def register(mcp):
    snapshots = OrderedDict()
    lock = Lock()

    @mcp.tool()
    def diff(names: list[str], since: str = "", geometry: bool = False) -> str:
        """Compare 1..100 named objects with prior token. geometry adds evaluated mesh and world transform hashes."""
        if not 1 <= len(names) <= 100:
            raise ValueError("need 1..100 names")
        c = Client()
        query = {"names": names, "limit": len(names)}
        if geometry:
            query["geometry"] = True
        data = c.call("inspect", query)
        key = (c.info["token"], data["scene"], geometry, tuple(sorted(set(names))))
        now = {obj["name"]: obj for obj in data["objects"]}
        # Store only row digests. Material lists and geometry metadata can be large.
        signatures = {
            name: hashlib.blake2b(
                json.dumps(row, separators=(",", ":"), ensure_ascii=False, sort_keys=True).encode(),
                digest_size=16,
            ).digest()
            for name, row in now.items()
        }
        token = uuid.uuid4().hex
        with lock:
            if since and (since not in snapshots or snapshots[since][0] != key):
                raise ValueError("wrong scope or expired token; refresh without since")
            old = snapshots[since][1] if since else {}
            snapshots[token] = (key, signatures)
            while len(snapshots) > 32:
                snapshots.popitem(last=False)
        return json.dumps(
            dict(
                token=token,
                changed=[v for k, v in now.items() if old.get(k) != signatures[k]],
                removed=sorted(old.keys() - now.keys()),
                missing=sorted(set(names) - now.keys()) if not since else [],
            ),
            ensure_ascii=False,
            separators=(",", ":"),
        )

    @mcp.tool()
    def pick_camera(x: float, y: float) -> str:
        """Current camera geometry hit at normalized top-left coords. Not viewport or stale frames."""
        return json.dumps(Client().call("pick_camera", {"x": x, "y": y}))

    if os.environ.get("BME_LAB_DOCS") == "1":
        from blmcp.tools.get_python_api_docs import register as docs

        docs(mcp)

    @mcp.tool()
    def recipe(
        action: str,
        name: str = "",
        source: str | None = None,
        revision: str = "",
        expected: str = "",
        old: str = "",
        new: str = "",
        params: dict | None = None,
        guarded: bool = False,
        timeout: int = 180,
        request_id: str | None = None,
    ) -> str:
        """Trusted Python build(params): list/put/get/check/patch/versions/activate/call. Pass expected=current hash to overwrite. Rechecks disk on call. guarded snapshots the scene."""
        return call_json("recipe", locals())

    @mcp.tool()
    def history(
        action: str = "status",
        label: str = "",
        version: str = "",
        session: str = "",
        confirm: bool = False,
        offset: int = 0,
        limit: int = 20,
        budget_mib: int | None = None,
        timeout: int = 180,
        request_id: str | None = None,
    ) -> str:
        """Scene snapshots: status, usage, sessions, log, checkpoint, branch(label), pin(version), unpin(confirm), prune(budget_mib, confirm to apply). undo/redo/switch(label)/restore(version)/resume(session) require confirm=true, open a working copy and reset Blender native undo."""
        args = locals()
        if budget_mib is None:
            args.pop("budget_mib")
        return call_json("history", args)

    @mcp.tool()
    def review(
        names: list[str],
        views: list[str] | None = None,
        detail: list[str] | None = None,
        size: int = 448,
        hd: int = 1280,
        padding: float = 0.08,
        timeout: int = 300,
    ) -> list:
        """Workbench geometry sheet. Auto views or 1..6 front/right/left/back/top/bottom/iso; detail is subset, ["@auto"] for small details or ["@smallest"] for a separate 256..3072px render."""
        from .images import sheet

        c = Client()
        frames = c.call(
            "review",
            dict(names=names, views=views, detail=detail, size=size, hd=hd, padding=padding),
            timeout=timeout,
        )["frames"]
        return sheet(c, frames)

    @mcp.tool()
    def viewport(
        names: list[str] | None = None,
        view: str = "",
        yaw: float = 0,
        pitch: float = 0,
        zoom: float = 1,
        shading: str = "",
        preview: int = 0,
    ) -> list:
        """Focus objects, orient like review, orbit in degrees, zoom, SOLID/WIREFRAME/MATERIAL. Optional preview 64..1024 in interactive Blender."""
        from .images import preview as read_preview

        if preview and not 64 <= preview <= 1024:
            raise ValueError("Invalid preview size")
        c = Client()
        state = c.call(
            "viewport", dict(names=names, view=view, yaw=yaw, pitch=pitch, zoom=zoom, shading=shading)
        )
        result = [json.dumps(state)]
        if preview and state["interactive"]:
            result.append(read_preview(c, f"viewport-{uuid.uuid4().hex}.png", preview, "viewport", None, 180))
        return result
