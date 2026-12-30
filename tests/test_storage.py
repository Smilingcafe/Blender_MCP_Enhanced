"""Chunk boundaries, retention and recovery under realistic Blender saves."""

import importlib.util
import json
import struct
from pathlib import Path
from types import SimpleNamespace

import pytest

from conftest import run_host

spec = importlib.util.spec_from_file_location(
    "snapshots", Path(__file__).resolve().parents[1] / "addon/enhanced_blender/snapshots.py"
)
store = importlib.util.module_from_spec(spec)
spec.loader.exec_module(store)
MB = store.MIB


def save(folder, i, data, **flags):
    key = f"{i:032x}"
    src = folder / (key + ".blend")
    src.write_bytes(data)
    m = dict(id=key, time=i, pinned=False, **store.store(src))
    m.update(flags)
    if "blocks" in m:
        src.unlink()
    src.with_suffix(".json").write_text(json.dumps(m))
    return key


@pytest.mark.parametrize("seekable", [False, True])
def test_shifted_frames_and_exact_round_trip(tmp_path, seekable):
    def packed(n):
        chunks = [b"a" * n, b"b" * MB, b"b" * MB, b"c" * (MB // 2)]
        raw = b"".join(chunks)
        if not seekable:
            return raw
        table = b"".join(struct.pack("<II", len(c), len(c)) for c in chunks)
        return (
            raw
            + struct.pack("<II", 0x184D2A5E, len(table) + 9)
            + table
            + struct.pack("<IBI", 4, 0, 0x8F92EAB1)
        )

    for i in (1, 2):
        data = packed(i)
        k = save(tmp_path, i, data)
        path = tmp_path / (k + ".json")
        dest = tmp_path / f"restore-{i}"
        store.materialize(path, dest)
        assert dest.read_bytes() == data
    if seekable:
        assert store.metadata(path)["added_bytes"] < 128
    assert store.usage(tmp_path)["saved_bytes"] > 0
    part = tmp_path / "blocks" / store.metadata(path)["blocks"][0]
    part.write_bytes(b"0" * part.stat().st_size)
    with pytest.raises(ValueError, match="damaged"):
        store.materialize(path, tmp_path / "broken")
    save(tmp_path, 3, data)
    store.materialize(path, tmp_path / "repaired")
    m = json.loads(path.read_text())
    m["blocks"].pop()
    path.write_text(json.dumps(m))
    with pytest.raises(ValueError, match="damaged"):
        store.metadata(path)


def test_shared_retention_and_legacy(tmp_path, monkeypatch):
    monkeypatch.setenv("BME_HISTORY_KEEP", "1")
    ids = [save(tmp_path, i, b"common".ljust(MB, b"0") + bytes([i]) * MB) for i in range(8)]
    old = save(tmp_path, 8, b"legacy")
    meta = tmp_path / (old + ".json")
    m = json.loads(meta.read_text())
    m.pop("pinned")
    meta.write_text(json.dumps(m))
    h = SimpleNamespace(
        root=tmp_path,
        head=ids[7],
        branches={"alt": ids[1]},
        undo=[ids[0], ids[4]],
        redo=[ids[2]],
        stacks={"alt": [[ids[5]], [ids[6]]]},
    )
    summary, victims, dead = store.plan(h, 1)
    assert summary["over_budget"] and summary["reclaim_bytes"] == 2 * MB
    assert [m["id"] for m in victims] == [ids[0], ids[3]]
    assert len(dead) == 2
    for k in dead:
        (tmp_path / "blocks" / k).unlink()
    store.materialize(tmp_path / (ids[1] + ".json"), tmp_path / "shared")
    store.materialize(meta, tmp_path / "old")
    assert (tmp_path / "old").read_bytes() == b"legacy"


def test_auto_retention_and_pin(tmp_path, monkeypatch):
    monkeypatch.setenv("BME_HISTORY_KEEP", "2")
    monkeypatch.setenv("BME_HISTORY_MAX", "6")
    with run_host(tmp_path) as c:

        def h(action, **kw):
            return c.call("history", dict(action=action, **kw))

        def edit(i):
            r = c.call(
                "execute",
                dict(
                    steps=[dict(op="transform", name="UnmanagedSentinel", location=[i, 0, 0])], guarded=True
                ),
            )
            assert r["ok"]
            return r["version"]

        base = h("checkpoint")["head"]
        pinned = edit(1)
        h("pin", version=pinned)
        alt = h("branch", label="other")["head"]
        for i in range(2, 9):
            edit(i)
        usage = h("usage")
        # Pinned base and edit, main undo point, fork, last two undo points and current head.
        assert usage["pruned"] == 11 and usage["versions"] == 7
        stats = h("status")["cleanup"]
        assert stats["over_budget"] and stats["protected"] == 7 and stats["excess_versions"] == 1
        log = h("log")["versions"]
        assert {pinned, base, alt} <= {v["id"] for v in log if not v.get("pruned")}
        expired = next(v for v in log if v.get("pruned"))
        assert expired["label"] and expired["sha256"]
        with pytest.raises(RuntimeError, match="pruned"):
            h("restore", version=expired["id"], confirm=True)
        for x in (7, 6):
            h("undo", confirm=True)
            assert c.call("inspect", dict(names=["UnmanagedSentinel"]))["objects"][0]["location"][0] == x
        h("redo", confirm=True)
        h("switch", label="main", confirm=True)
        h("switch", label="other", confirm=True)
        h("redo", confirm=True)
        with pytest.raises(RuntimeError, match="confirm"):
            h("unpin", version=pinned)
        h("unpin", version=pinned, confirm=True)
        h("restore", version=base, confirm=True)


def test_chunked_resume_and_manual_cleanup(tmp_path, monkeypatch):
    monkeypatch.setenv("BME_HISTORY_KEEP", "1")
    with run_host(tmp_path) as c:
        code = """def build(params):
    import numpy as np
    mesh=bpy.data.meshes.new("Heavy")
    mesh.vertices.add(160000)
    mesh.vertices.foreach_set("co",np.random.default_rng(10).random(480000,dtype='f'))
    mesh.update()
    bpy.context.scene.collection.objects.link(bpy.data.objects.new("Heavy",mesh))"""
        c.call("recipe", dict(action="put", name="heavy", source=code))
        c.call("recipe", dict(action="call", name="heavy"))
        cp = c.call("history", dict(action="checkpoint"))
        assert (Path(cp["storage"]) / "blocks").is_dir()
        for i in (1, 2, 3):
            assert c.call(
                "execute", dict(steps=[dict(op="transform", name="Heavy", location=[i, 0, 0])], guarded=True)
            )["ok"]
        usage = c.call("history", dict(action="usage"))
        assert usage["saved_bytes"] > MB
        original = c.call("history")["head"]
    with run_host(tmp_path) as c:

        def h(action, **kwargs):
            return c.call("history", dict(action=action, **kwargs))

        r = h("resume", session=cp["session"], confirm=True)
        assert r["head"] == original
        plan = h("prune", budget_mib=1)
        assert plan["count"] and h("usage")["pruned"] == 0
        assert dict(plan, applied=True) == h("prune", budget_mib=1, confirm=True)
        assert h("usage")["snapshots_bytes"] == plan["remaining_bytes"]
        assert h("usage", session=cp["session"])["pruned"] == 0
        old = Path(r["file"])
        u = h("undo", confirm=True)
        assert not old.exists()
        edited = Path(u["file"])
        with edited.open("ab") as w:
            w.write(b"changed by user")
        h("redo", confirm=True)
        assert edited.is_file()
        h("restore", version=cp["head"], confirm=True)
        assert c.call("inspect", dict(names=["Heavy"]))["objects"][0]["location"] == [0, 0, 0]


def test_no_useless_pruning_of_shared_versions(tmp_path, monkeypatch):
    monkeypatch.setenv("BME_HISTORY_KEEP", "1")
    monkeypatch.setenv("BME_HISTORY_MAX", "0")
    ids = [save(tmp_path, i, b"z" * MB + b"a" * MB) for i in range(5)]
    h = SimpleNamespace(root=tmp_path, head=ids[-1], branches={}, undo=ids[:-1], redo=[], stacks={})
    summary, victims, dead = store.plan(h, 1)
    assert not victims and not dead
    assert summary["over_budget"] and summary["excess_bytes"] == MB
    monkeypatch.setenv("BME_HISTORY_MAX", "3")
    summary, victims, dead = store.plan(h, 1)
    assert summary["count"] == 2 and not dead
    assert [m["id"] for m in victims] == ids[:2]
