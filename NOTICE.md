# Attribution and licensing

Combined project © 2026 contributors, GPL-3.0-or-later. See LICENSE. No warranty. Unofficial integration, no endorsement. Modifications made 2026-12-26 and 2026-12-31.

* [Frugal Blender MCP](https://github.com/mohakmalviya/frugal-blender-mcp/tree/baf53a98a637e98eebd60969f5a074eb73c6ac0a), © 2026 Mohak Malviya. Original MIT terms in licenses/Frugal-MIT.txt. Adapted server, client, installation and build files, add-on, host and tests. Changes include module names, connection paths, registration, picking, comparison tools and tests. Unmodified upstream portions retain MIT terms.
* [MCP for Blender](https://github.com/ahujasid/mcp-for-blender/blob/ed60f22a78d1a30e57178622092dcb6bda0fa9e6/addon.py), © 2025 Siddharth Ahuja, GPL-3.0-or-later. Adapted pick_viewport_object for current camera geometry ray casting in addon/enhanced_blender/enhanced.py. Historical notice in licenses/Ahuja-history.txt.
* [Blender Lab](https://projects.blender.org/lab/blender_mcp/commit/dbbf836ad4b1025f14a2b3b504c43903f39e0b04), Blender Authors, GPL-3.0-or-later. Optional external Python module, no Lab docs or data bundled. Check separate notices before redistributing documentation or third-party assets.

0.3.0 changes, 2026-12-26. Added local recipe compilation, file-backed scene checkpoints and recovery, viewport navigation, geometry sheets, documentation and tests. Changes to Frugal-derived modules include the permission panel, guarded execution, recipe operation, bridge lifecycle and MCP schema. New modules use GPL-3.0-or-later. The external Lab Python package is optional and is not part of this distribution.

0.3.1 changes, 2026-12-31. Updated the bridge, MCP server and Blender add-on to handle large object selections, optional evaluated mesh comparisons, preview budgets, request replay, hot reload and checkpoint recovery. Added regression tests and updated documentation. No new third-party assets or modules are bundled.

0.3.2 changes, 2026-12-31. Added session-local snapshot deduplication, retention policies, cleanup previews, integrity checks and coverage for the Blender history tools. No additional runtime dependencies.
