"""Blender MCP tools. Detailed operation descriptions are fetched on demand."""

import json
import os
import uuid

from mcp.server.fastmcp import FastMCP, Image
from mcp.server.fastmcp import server as fastmcp_server

from .client import Client
from .enhanced import register


def lean(schema):
    """Trim generated JSON Schema noise the model never reads; tool definitions are resent every request."""
    if isinstance(schema, list):
        return [lean(item) for item in schema]
    if not isinstance(schema, dict):
        return schema
    options = schema.get("anyOf")
    if "default" in schema and schema["default"] is None and isinstance(options, list) and len(options) == 2:
        if {"type": "null"} in options:
            # Optional[X] = None: omitting the argument already means None.
            rest = {k: v for k, v in schema.items() if k not in ("anyOf", "default")}
            return lean({**rest, **next(o for o in options if o != {"type": "null"})})
    return {
        key: {name: lean(prop) for name, prop in value.items()} if key == "properties" else lean(value)
        for key, value in schema.items()
        if key != "title" and not (key == "additionalProperties" and value is True)
    }


class LeanFastMCP(FastMCP):
    def tool(self, *args, **kwargs):
        # SDK 1.x otherwise sends the same JSON string twice (text + result).
        if os.environ.get("BME_STRUCTURED_OUTPUT") != "1":
            kwargs.setdefault("structured_output", False)
        return super().tool(*args, **kwargs)

    async def list_tools(self):
        tools = await super().list_tools()
        for tool in tools:
            tool.description = " ".join((tool.description or "").split())
            tool.inputSchema = lean(tool.inputSchema)
        return tools


# Resolve the SDK's lifespan annotation before pydantic-settings reads sources.
# Older/newer SDKs may have no such model or may have resolved it already.
_settings = getattr(fastmcp_server, "Settings", None)
if getattr(_settings, "__pydantic_complete__", True) is False:
    _settings.model_rebuild()

mcp = LeanFastMCP(
    "blender-mcp-enhanced",
    instructions=(
        "Discover an operation before use. Batch related edits. Inspect narrowly; capture only when visual feedback "
        "is needed. Existing scenes are editable. Discover python for full bpy access (must be enabled in Blender). Unless guarded, failures persist; inspect before retrying."
    ),
)


def compact(result):
    return json.dumps(result, separators=(",", ":"), allow_nan=False, ensure_ascii=False)


@mcp.tool()
def inspect(names: list[str] | None = None, limit: int = 20, offset: int = 0, geometry: bool = False) -> str:
    """Read a bounded scene summary; pass names for detailed object properties."""
    query = {"names": names, "limit": limit, "offset": offset}
    if geometry:
        query["geometry"] = True
    return compact(Client().call("inspect", query))


@mcp.tool()
def discover(operation: str | None = None) -> str:
    """List operation summaries, or fetch one operation's arguments."""
    return compact(Client().call("discover", {"operation": operation}))


@mcp.tool()
def execute(
    steps: list[dict],
    dry_run: bool = False,
    timeout: int = 180,
    guarded: bool = False,
    label: str = "batch",
    request_id: str | None = None,
) -> str:
    """Execute up to 100 {'op': name, ...arguments} steps. Returns counts/errors, not full scene data.

    dry_run checks syntax/permissions only. guarded=true snapshots and rolls back scene on failure (needs history,save,write). Default partial.
    """
    if not 1 <= timeout <= 86400:
        raise ValueError("timeout must be 1..86400 seconds; timeout does not cancel Blender work")
    return compact(
        Client().call(
            "execute",
            {"steps": steps, "dry_run": dry_run, "guarded": guarded, "label": label},
            timeout=timeout,
            request_id=request_id,
        )
    )


@mcp.tool()
def capture(size: int = 512, view: str = "camera", engine: str | None = None, timeout: int = 180) -> Image:
    """PNG preview, longest edge 64..1024, scene aspect ratio: camera render or viewport (interactive only).

    Defaults to EEVEE. Use SCENE to preserve project shading or CYCLES for ray tracing.
    """
    from .images import preview

    return preview(Client(), f"preview-{uuid.uuid4().hex}.png", size, view, engine, timeout)


register(mcp)


def main():
    import argparse

    from . import __version__, install

    parser = argparse.ArgumentParser(
        prog="blender-mcp-enhanced", description="Run the MCP server (default) or install the Blender add-on."
    )
    parser.add_argument("--version", action="version", version=__version__)
    commands = parser.add_subparsers(dest="command")
    setup = commands.add_parser("install-addon", help="Copy the Blender add-on into Blender's user scripts")
    setup.add_argument("--blender-version", help="Target a specific Blender, e.g. 5.1 (default: newest)")
    setup.add_argument("--zip", metavar="PATH", help="Write an add-on ZIP for Install from Disk instead")
    args = parser.parse_args()
    if args.command is None:
        mcp.run(transport="stdio")
        return
    try:
        if args.zip:
            print(f"Wrote {install.write_zip(args.zip)}")
            print("In Blender: Edit > Preferences > Add-ons > Install from Disk, then pick that file.")
            return
        print(f"Installed to {install.install(args.blender_version)}")
    except FileNotFoundError as exc:
        raise SystemExit(str(exc)) from exc
    print("Next, in Blender: Edit > Preferences > Add-ons, enable 'Blender MCP Enhanced',")
    print("then open the 3D Viewport sidebar (N) > Enhanced MCP > Start bridge.")


if __name__ == "__main__":
    main()
