# SPDX-License-Identifier: GPL-3.0-or-later
"""Trusted local recipes and immutable Blender checkpoints. Blender main thread only."""

import ast
import contextlib
import hashlib
import json
import re
import shutil
import time
import uuid
from pathlib import Path
from collections import OrderedDict

import bpy

from .extended import BoundedOutput
from . import snapshots as store
from .snapshots import replace


def uid():
    return uuid.uuid4().hex


def checked(value, pattern=r"[a-f0-9]{32}"):
    if not isinstance(value, str) or not re.fullmatch(pattern, value):
        raise ValueError("Invalid identifier")
    return value


def recipe_bytes(path):
    if path.is_symlink():
        raise ValueError("Unexpected recipe link")
    with path.open("rb") as source:
        raw = source.read(131073)
    if len(raw) > 131072:
        raise ValueError("Maximum recipe size 128 KiB")
    return raw


class Recipes:
    def __init__(self, engine):
        self.engine = engine
        self.root = engine.output_dir / "recipes"
        self.cache = OrderedDict()

    def compile(self, name, raw):
        if len(raw) > 131072:
            raise ValueError("Maximum recipe size 128 KiB")
        key = hashlib.sha256(raw).hexdigest()
        if key in self.cache:
            self.cache.move_to_end(key)
            return key, self.cache[key], True
        tree = ast.parse(raw.decode("utf-8-sig"))
        if not any(isinstance(node, ast.FunctionDef) and node.name == "build" for node in tree.body):
            raise ValueError("Define def build(params)")
        code = compile(tree, "<recipe-" + key[:10] + ">", "exec")
        self.cache[key] = code
        if len(self.cache) > 64:
            self.cache.popitem(last=False)
        return key, code, False

    def request(
        self,
        action,
        name="",
        source=None,
        revision="",
        expected="",
        old="",
        new="",
        params=None,
        guarded=False,
    ):
        if "python" not in self.engine.permissions:
            raise PermissionError("Enable Python for trusted recipes")
        self.root.mkdir(exist_ok=True, parents=True)
        if action == "list":
            return {"folder": str(self.root), "names": sorted(p.stem for p in self.root.glob("*.py"))}
        name = checked(name, r"[A-Za-z][A-Za-z0-9_]{0,63}")
        path = self.root / (name + ".py")
        archive = self.root / name
        if path.is_symlink() or archive.is_symlink():
            raise ValueError("Unexpected link")
        if action == "versions":
            return {
                "versions": [
                    p.stem
                    for p in sorted(archive.glob("*.py"), key=lambda p: p.stat().st_mtime_ns, reverse=True)
                ]
            }
        pinned = revision and action in {"call", "get", "check", "activate"}
        needs_active = not pinned or expected or action in {"get", "activate"}
        current = recipe_bytes(path) if needs_active and path.exists() else None
        prior = hashlib.sha256(current).hexdigest() if current is not None else ""
        if expected and expected != prior:
            raise ValueError("Recipe changed; inspect and retry")
        if action in {"put", "patch", "activate"} and prior and not expected:
            raise ValueError("Supply expected=current hash before replacing a recipe")
        raw = current
        if action == "put":
            if not isinstance(source, str):
                raise ValueError("Supply UTF-8 recipe source")
            raw = source.encode("utf-8")
        elif action == "patch":
            if current is None:
                raise ValueError("Unknown recipe")
            text = current.decode("utf-8")
            if not old or text.count(old) != 1:
                raise ValueError("Patch must match exactly once")
            raw = text.replace(old, new, 1).encode("utf-8")
        elif action == "activate" or revision:
            if action not in {"get", "activate", "call", "check"}:
                raise ValueError("Unsupported revision selector")
            raw = recipe_bytes(archive / (checked(revision, r"[a-f0-9]{64}") + ".py"))
            if hashlib.sha256(raw).hexdigest() != revision:
                raise ValueError("Revision mismatch")
        if raw is None:
            raise ValueError("Unknown recipe")
        if action == "get":
            return {"source": raw.decode("utf-8"), "current": prior}
        if action not in {"put", "patch", "activate", "call", "check"}:
            raise ValueError("Unknown recipe action")
        key, code, hit = self.compile(name, raw)
        meta = {"revision": key, "cache_hit": hit, "name": name}
        archive.mkdir(exist_ok=True)
        slot = archive / (key + ".py")
        if slot.is_symlink():
            raise ValueError("Unexpected recipe link")
        if not slot.exists():
            replace(slot, raw)
        if action in {"put", "patch", "activate"}:
            replace(path, raw)
        if action != "call":
            return meta
        if "write" not in self.engine.permissions:
            raise PermissionError("Enable write")

        def invoke():
            ctx = {"bpy": bpy, "__name__": "bme_recipe", "output_dir": str(self.engine.output_dir)}
            out = BoundedOutput(2000)
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                exec(code, ctx)
                value = ctx["build"]({} if params is None else params)
                encoded = json.dumps(value, allow_nan=False, ensure_ascii=False)
            return dict(
                meta,
                ok=True,
                stdout=out.text,
                stdout_truncated=out.total > 2000,
                value=value if len(encoded) <= 4000 else encoded[:4000],
                truncated=len(encoded) > 4000,
            )

        result = self.engine.history.run(invoke, "recipe " + name + "@" + key[:12], guarded)
        return dict(meta, **result)


class History:
    def __init__(self, engine):
        self.engine = engine
        self.base = engine.output_dir / "history"
        self.session = uid()
        self.root = self.base / self.session
        self.working = None
        self.cleanup = {}
        self.loading = False
        self.head = None
        self.undo = []
        self.redo = []
        self.branches = {}
        self.stacks = {}
        self.branch = "main"

    def require(self):
        if not {"write", "save", "history"} <= self.engine.permissions:
            raise PermissionError("Enable history, write and save")
        if bpy.context.mode != "OBJECT" or any(bpy.app.is_job_running(x) for x in ("RENDER", "COMPOSITE")):
            raise RuntimeError("Use Object mode and finish rendering first")

    def save_state(self, maintain=True):
        state = dict(
            head=self.head,
            undo=self.undo,
            redo=self.redo,
            branches=self.branches,
            branch=self.branch,
            stacks=self.stacks,
        )
        replace(self.root / "state.json", json.dumps(state).encode())

        if maintain:
            # Maintenance cannot turn a committed edit into a failed operation.
            try:
                self.cleanup = self.prune(True)
            except Exception as exc:
                self.cleanup = {"error": str(exc)}

    def prune(self, confirm, budget_mib=None):
        summary, victims, dead = store.plan(self, budget_mib)
        if not confirm or not victims:
            return summary
        ids = {m["id"] for m in victims}

        def trim(stack):
            # Never silently jump a gap in a linear undo sequence.
            start = max((i + 1 for i, key in enumerate(stack) if key in ids), default=0)
            return stack[start:]

        old = self.undo, self.stacks
        self.undo = trim(self.undo)
        self.stacks = {k: [trim(u), r] for k, (u, r) in self.stacks.items()}
        try:
            self.save_state(maintain=False)
        except Exception:
            self.undo, self.stacks = old
            raise
        # Forget pointers before dropping payloads. A crash can strand bytes,
        # but never leaves a retained version dependent on a removed ancestor.
        for m in victims:
            m.pop("blocks", None)
            m.pop("index_hash", None)
            m["pruned"] = True
            replace(self.root / (m["id"] + ".json"), json.dumps(m).encode())
        for key in dead:
            path = self.root / (key + ".blend") if len(key) == 32 else store.block_dir(self.root) / key
            path.unlink(missing_ok=True)
        return summary

    def snapshot(self, label, parent, pinned=False):
        self.require()
        self.root.mkdir(exist_ok=True, parents=True)
        if not isinstance(label, str) or len(label) > 128:
            raise ValueError("label must be <=128 characters")
        token = uid()
        path = self.root / (token + ".blend")
        new_blocks = []
        try:
            return self._write_snapshot(path, token, label, parent, pinned, new_blocks)
        except Exception:
            path.unlink(missing_ok=True)
            if not path.with_suffix(".json").exists():
                for part in new_blocks:
                    part.unlink(missing_ok=True)
            raise

    def _write_snapshot(self, path, token, label, parent, pinned, new_blocks):
        result = bpy.ops.wm.save_as_mainfile(
            filepath=str(path), copy=True, compress=True, check_existing=False, relative_remap=True
        )
        if "FINISHED" not in result or not path.is_file():
            raise RuntimeError("Checkpoint failed")
        info = dict(
            id=token,
            label=label,
            parent=parent,
            branch=self.branch,
            time=time.time(),
            pinned=pinned,
            **store.store(path, new_blocks),
        )
        if "blocks" in info:
            path.unlink()
        replace(path.with_suffix(".json"), json.dumps(info).encode())
        return token

    def load(self, token, session=None):
        self.require()
        folder = self.base / checked(session or self.session)
        meta = folder / (checked(token) + ".json")
        dest = folder / ("working-" + uid() + ".blend")
        previous = self.working
        current = Path(bpy.data.filepath)
        try:
            checksum = store.materialize(meta, dest)
        except Exception:
            dest.unlink(missing_ok=True)
            raise
        self.loading = True
        try:
            status = bpy.ops.wm.open_mainfile(filepath=str(dest), load_ui=False, use_scripts=False)
            if "FINISHED" not in status:
                raise RuntimeError("Blender refused checkpoint")
        finally:
            self.loading = False
        self.working = (dest, checksum)
        # Only our own previous untouched reconstruction is disposable.
        if previous and current == previous[0] and current.parent == self.root and current != dest:
            try:
                if current.is_file() and not current.is_symlink() and store.digest(current) == previous[1]:
                    current.unlink()
            except OSError:
                pass
        return str(dest)

    def record(self, target, previous):
        if previous:
            self.undo.append(previous)
        self.redo.clear()
        self.head = target
        self.branches[self.branch] = target
        self.save_state()

    def run(self, fn, label, guarded):
        if type(guarded) is not bool:
            raise ValueError("guarded must be boolean")
        if not guarded:
            return fn()
        if not isinstance(label, str) or len(label) > 128:
            raise ValueError("label must be <=128 characters")
        before = self.snapshot("before " + label[:120], self.head)
        old = (self.head, self.undo.copy(), self.redo.copy(), self.branches.copy())
        try:
            result = fn()
            if result.get("ok"):
                after = self.snapshot(label, before)
                self.record(after, before)
                return dict(result, session=self.session, before=before, version=after)
        except Exception as exc:
            result = {"ok": False, "error": str(exc)}
        result.pop("note", None)
        result.update(before=before, session=self.session, rolled_back=False)
        try:
            self.head, self.undo, self.redo, self.branches = old
            if bpy.context.mode != "OBJECT" and bpy.ops.object.mode_set.poll():
                bpy.ops.object.mode_set(mode="OBJECT")
            result["working_copy"] = self.load(before)
            result["rolled_back"] = True
            result["changed"] = 0
            self.head = before
            self.branches[self.branch] = before
            self.save_state()
        except Exception as exc:
            result["recovery_error"] = str(exc)
        return result

    def request(
        self,
        action="status",
        label="",
        version="",
        session="",
        confirm=False,
        offset=0,
        limit=20,
        budget_mib=None,
    ):
        self.require()
        if not 1 <= limit <= 100 or offset < 0:
            raise ValueError("limit 1..100, offset >=0")
        if action == "sessions":
            rows = sorted(
                (p for p in self.base.glob("*") if p.is_dir()), key=lambda p: p.stat().st_mtime, reverse=True
            )
            return {"sessions": [p.name for p in rows[offset : offset + limit]], "active": self.session}
        folder = self.base / checked(session or self.session)
        if folder.is_symlink():
            raise ValueError("Unexpected history link")
        if action == "usage":
            return dict(
                session=folder.name,
                **store.usage(folder),
                policy=store.policy(),
                free_bytes=shutil.disk_usage(self.engine.output_dir).free,
            )
        if action == "log":
            rows = sorted(store.entries(folder), key=lambda m: m["time"], reverse=True)
            return {
                "session": folder.name,
                "count": len(rows),
                "versions": [
                    {
                        **{k: v for k, v in row.items() if k not in ("blocks", "index_hash")},
                        "pinned": row.get("pinned", True),
                        "pruned": row.get("pruned", False),
                    }
                    for row in rows[offset : offset + limit]
                ],
            }
        if action == "resume":
            if confirm is not True or folder == self.root:
                raise ValueError("Supply a previous session and confirm=true")
            state = json.loads((folder / "state.json").read_text())
            recovery = self.snapshot("before resume", self.head, pinned=True)
            previous = self.session
            # Isolate the resumed history from other Blender instances and user edits.
            synced = History(self.engine)
            synced.root.mkdir(parents=True)
            try:
                store.copy_session(folder, synced.root)
                for attr in ("head", "undo", "redo", "branch", "branches", "stacks"):
                    setattr(synced, attr, state[attr])
                synced.save_state(maintain=False)
                self.load(synced.head, synced.session)
                synced.working = self.working
            except Exception:
                # Only discard our own failed import, never a prior session or the recovery point.
                if not bpy.data.filepath or Path(bpy.data.filepath).parent != synced.root:
                    shutil.rmtree(synced.root, ignore_errors=True)
                raise
            self.__dict__.update(synced.__dict__)
            return dict(self.request(), previous_session=previous, recovery=recovery)
        if session and session != self.session and action != "restore":
            raise ValueError("Use restore to import an older version")
        if action == "prune":
            result = self.prune(confirm is True, budget_mib)
            if confirm is True:
                self.cleanup = result
            return dict(result, applied=confirm is True)
        if action in {"pin", "unpin"}:
            if action == "unpin" and confirm is not True:
                raise ValueError("Unpin requires confirm=true")
            path = self.root / (checked(version) + ".json")
            entry = store.metadata(path)
            if entry.get("pruned"):
                raise ValueError("Snapshot already pruned")
            entry["pinned"] = action == "pin"
            replace(path, json.dumps(entry).encode())
            return dict(version=version, pinned=entry["pinned"])
        if action == "checkpoint":
            self.record(self.snapshot(label or "checkpoint", self.head, pinned=True), self.head)
        elif action == "branch":
            key = checked(label, r"[A-Za-z0-9_.-]{1,48}")
            if key in self.branches or key == self.branch:
                raise ValueError("Branch exists")
            self.branches[self.branch] = self.snapshot("branch point", self.head, pinned=True)
            self.head = self.branches[self.branch]
            self.stacks[self.branch] = [self.undo.copy(), self.redo.copy()]
            self.branch = key
            self.branches[key] = self.head
            self.redo.clear()
            self.save_state()
        elif action in {"undo", "redo", "restore", "switch"}:
            if confirm is not True:
                raise ValueError("confirm=true opens a working copy and resets native undo")
            target = version
            if action in {"undo", "redo"}:
                stack = self.undo if action == "undo" else self.redo
                if not stack:
                    raise ValueError("No " + action)
                target = stack[-1]
            if action == "switch":
                if label == self.branch or label not in self.branches:
                    raise ValueError("Choose a different existing branch")
                target = self.branches[label]
            checked(target)
            if store.metadata(folder / (target + ".json")).get("pruned"):
                raise ValueError("Snapshot pruned; only the log entry remains")
            backup = self.snapshot("safety before " + action, self.head)
            self.load(target, session)
            if action in {"undo", "redo"}:
                stack.pop()
                (self.redo if action == "undo" else self.undo).append(backup)
            elif action == "switch":
                self.branches[self.branch] = backup
                self.stacks[self.branch] = [self.undo, self.redo]
                self.branch = label
                self.undo, self.redo = self.stacks.pop(label, [[], []])
            else:
                self.undo.append(backup)
                self.redo.clear()
                if folder != self.root:
                    target = self.snapshot("import " + session + "/" + target, None)
            self.head = target
            self.branches[self.branch] = target
            self.save_state()
        elif action != "status":
            raise ValueError("Invalid history action")
        return dict(
            session=self.session,
            head=self.head,
            branch=self.branch,
            branches=self.branches,
            storage=str(self.root),
            cleanup=self.cleanup,
            undo=len(self.undo),
            redo=len(self.redo),
            file=bpy.data.filepath,
        )
