# SPDX-License-Identifier: GPL-3.0-or-later
"""Session-local, immutable chunks. Restore by manifest, never by replaying parents."""

import hashlib
import json
import os
import re
import shutil
import struct
import uuid
from collections import Counter

MIB = 1 << 20
CHUNK = re.compile("[a-f0-9]{64}")
VERSION = re.compile("[a-f0-9]{32}")


def replace(path, content):
    tmp = path.with_name(uuid.uuid4().hex + ".tmp")
    try:
        tmp.write_bytes(content)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def spans(f, size):
    # Blender's seekable Zstandard output ends with a skippable frame containing
    # (compressed size, raw size[, checksum]) rows and a nine-byte footer.
    if size >= 17:
        f.seek(size - 9)
        count, flags, magic = struct.unpack("<IBI", f.read(9))
        stride = 12 if flags & 128 else 8
        length = 17 + count * stride
        if magic == 0x8F92EAB1 and 0 < count <= 262144 and length < size:
            f.seek(size - length)
            if struct.unpack("<II", f.read(8)) == (0x184D2A5E, length - 8):
                table = f.read(count * stride)
                lengths = [v[0] for v in struct.iter_unpack("<II4x" if stride == 12 else "<II", table)]
                if min(lengths) > 0 and max(lengths) <= 8 * MIB and sum(lengths) + length == size:
                    return lengths + [length]
    # Nonseekable / future formats are opaque byte streams. Never decode or rewrite them.
    return [min(MIB, size - off) for off in range(0, size, MIB)]


def block_dir(folder):
    directory = folder / "blocks"
    if folder.is_symlink() or directory.is_symlink():
        raise ValueError("Unexpected history link")
    return directory


def manifest_hash(keys):
    return hashlib.sha256("".join(keys).encode("ascii")).hexdigest()


def store(path, new_blocks=None):
    size = path.stat().st_size
    if not size:
        raise ValueError("Empty snapshot")
    if size < MIB:
        return dict(size=size, sha256=digest(path), added_bytes=size)
    directory = block_dir(path.parent)
    directory.mkdir(exist_ok=True)
    full = hashlib.sha256()
    keys = []
    added = 0
    with path.open("rb") as f:
        lengths = spans(f, size)
        f.seek(0)
        for n in lengths:
            data = f.read(n)
            if len(data) != n:
                raise IOError("Short snapshot")
            full.update(data)
            key = hashlib.sha256(data).hexdigest()
            keys.append(key)
            part = directory / key
            if part.is_symlink():
                raise ValueError("Unexpected block link")
            if not part.exists():
                replace(part, data)
                if new_blocks is not None:
                    new_blocks.append(part)
                added += n
            elif part.stat().st_size != n or digest(part) != key:
                # Fresh bytes with this exact hash also repair earlier references.
                replace(part, data)
    return dict(
        size=size, sha256=full.hexdigest(), blocks=keys, index_hash=manifest_hash(keys), added_bytes=added
    )


def metadata(path):
    if path.is_symlink() or not VERSION.fullmatch(path.stem):
        raise ValueError("Invalid history entry")
    m = json.loads(path.read_text(encoding="utf8"))
    if m.get("id") != path.stem or type(m.get("size")) is not int or m["size"] <= 0:
        raise ValueError("Invalid snapshot metadata")
    if "blocks" in m or "index_hash" in m:
        keys = m.get("blocks")
        if (
            not isinstance(keys, list)
            or not keys
            or not all(CHUNK.fullmatch(k) for k in keys)
            or manifest_hash(keys) != m.get("index_hash")
        ):
            raise ValueError("Snapshot index damaged")
    return m


def materialize(meta, dest):
    m = metadata(meta)
    directory = block_dir(meta.parent)
    if m.get("pruned"):
        raise ValueError("Snapshot pruned; only the log entry remains")
    if "blocks" in m:
        with dest.open("xb") as out:
            for key in m["blocks"]:
                part = directory / key
                if part.is_symlink() or not part.is_file() or part.stat().st_size > m["size"] - out.tell():
                    raise ValueError("Snapshot block missing or damaged")
                with part.open("rb") as src:
                    shutil.copyfileobj(src, out, MIB)
    else:
        src = meta.with_suffix(".blend")
        if src.is_symlink():
            raise ValueError("Unexpected snapshot link")
        shutil.copyfile(src, dest)
    if dest.stat().st_size != m["size"] or digest(dest) != m["sha256"]:
        raise ValueError("Snapshot damaged or modified")
    return m["sha256"]


def entries(folder):
    return [metadata(p) for p in folder.glob("?" * 32 + ".json")]


def copy_session(folder, target):
    # One copy per distinct chunk, even if hundreds of versions use it.
    directory = block_dir(folder)
    seen = set()
    for m in entries(folder):
        meta = folder / (m["id"] + ".json")
        shutil.copyfile(meta, target / meta.name)
        if m.get("pruned"):
            continue
        if "blocks" not in m:
            src = meta.with_suffix(".blend")
            if src.is_symlink():
                raise ValueError("Unexpected snapshot link")
            shutil.copyfile(src, target / src.name)
        else:
            block_dir(target).mkdir(exist_ok=True)
            for key in m["blocks"]:
                if key not in seen:
                    src = directory / key
                    if src.is_symlink():
                        raise ValueError("Unexpected block link")
                    shutil.copyfile(src, block_dir(target) / key)
                    seen.add(key)


def inventory(folder):
    directory = block_dir(folder)
    sizes = {}
    working = 0
    for p in directory.glob("*"):
        if CHUNK.fullmatch(p.name) and not p.is_symlink() and p.is_file():
            sizes[p.name] = p.stat().st_size
    for p in folder.glob("*.blend"):
        if p.is_symlink() or not p.is_file():
            continue
        if p.name.startswith("working-"):
            working += p.stat().st_size
        elif VERSION.fullmatch(p.stem):
            sizes[p.stem] = p.stat().st_size
    return sizes, working


def usage(folder):
    sizes, working = inventory(folder)
    rows = entries(folder)
    active = [m for m in rows if not m.get("pruned")]
    logical = sum(m["size"] for m in active)
    physical = sum(sizes.values())
    return dict(
        snapshots_bytes=physical,
        working_bytes=working,
        logical_bytes=logical,
        saved_bytes=max(0, logical - physical),
        total_bytes=physical + working,
        versions=len(active),
        pruned=len(rows) - len(active),
    )


def setting(name, default):
    val = os.environ.get("BME_HISTORY_" + name, "")
    return int(val) if re.fullmatch("[0-9]{1,8}", val) else default


def policy():
    return dict(
        budget_mib=setting("MIB", 2048), keep=max(1, setting("KEEP", 8)), max_versions=setting("MAX", 96)
    )


def plan(history, budget_mib=None):
    limits = policy()
    if budget_mib is not None:
        if type(budget_mib) is not int or budget_mib < 0:
            raise ValueError("budget_mib must be a nonnegative integer")
        limits["budget_mib"] = budget_mib
    keep = limits["keep"]
    folder = history.root
    sizes, _ = inventory(folder)
    active = sorted((m for m in entries(folder) if not m.get("pruned")), key=lambda m: m["time"])
    must = {history.head, *history.branches.values(), *history.redo, *history.undo[-keep:]}
    for undo, redo in history.stacks.values():
        must.update(undo[-keep:])
        must.update(redo)
    must.update(m["id"] for m in active[-keep:])
    # Legacy checkpoints default to pinned unless explicitly released.
    must.update(m["id"] for m in active if m.get("pinned", True))
    refs = Counter(k for m in active for k in m.get("blocks", [m["id"]]))
    if set(refs) - sizes.keys() or must - {None} - {m["id"] for m in active}:
        raise ValueError("Incomplete history; cleanup skipped")
    before = remaining = sum(sizes.values())
    victims = []

    def over():
        return bool(
            (limits["budget_mib"] and remaining > limits["budget_mib"] * MIB)
            or (limits["max_versions"] and len(active) - len(victims) > limits["max_versions"])
        )

    for m in active:
        if not over():
            break
        if m["id"] in must:
            continue
        victims.append(m)
        for key in m.get("blocks", [m["id"]]):
            refs[key] -= 1
            if not refs[key]:
                remaining -= sizes[key]
    # Keep history with zero marginal payload cost when the version count permits it.
    # Prefer newer points. Never keep a partial manifest.
    for m in reversed(victims.copy()):
        if limits["max_versions"] and len(active) - len(victims) >= limits["max_versions"]:
            break
        if "blocks" in m and all(refs[k] for k in m["blocks"]):
            victims.remove(m)
            refs.update(m["blocks"])
    summary = dict(
        **limits,
        protected=len(must - {None}),
        protected_bytes=sum(
            sizes[k] for k in {k for m in active if m["id"] in must for k in m.get("blocks", [m["id"]])}
        ),
        excess_versions=max(0, len(active) - len(victims) - limits["max_versions"])
        if limits["max_versions"]
        else 0,
        excess_bytes=max(0, remaining - limits["budget_mib"] * MIB) if limits["budget_mib"] else 0,
        count=len(victims),
        versions=[m["id"] for m in victims[:100]],
        reclaim_bytes=before - remaining,
        over_budget=over(),
        remaining_bytes=remaining,
    )
    return summary, victims, [k for k in refs if refs[k] == 0]
