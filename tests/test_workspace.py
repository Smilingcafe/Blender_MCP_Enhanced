import pytest


def test_history(blender):
    def h(action, **kw):
        return blender.call("history", dict(action=action, confirm=True, **kw))

    def pos():
        return blender.call("inspect", {"names": ["Wand"]})["objects"][0]["location"][0]

    def edit(x, fail=False):
        steps = [dict(op="transform", name="Wand", location=[x, 0, 0])]
        if fail:
            steps.append(dict(op="transform", name="NotHere", location=[0] * 3))
        return blender.call("execute", dict(steps=steps, guarded=True))

    blender.call("execute", {"steps": [dict(op="primitive", name="Wand", kind="cube")]})
    original = h("checkpoint", label="initial")
    assert edit(4)["ok"]
    h("undo")
    assert pos() == 0
    h("redo")
    assert pos() == 4
    h("branch", label="B")
    edit(7)
    h("switch", label="main")
    assert pos() == 4
    h("switch", label="B")
    assert pos() == 7
    assert edit(16, True)["rolled_back"]
    assert pos() == 7
    h("restore", version=original["head"])
    assert pos() == 0
    assert h("log")["count"] > 5
    with pytest.raises(RuntimeError, match="confirm"):
        blender.call("history", dict(action="undo"))


def test_recipe(blender):
    def r(action, **kw):
        return blender.call("recipe", dict(name="star", action=action, **kw))

    rev = r("put", source="def build(params): return params['size']*2")["revision"]
    assert r("call", params={"size": 3})["value"] == 6
    rev2 = r("patch", expected=rev, old="*2", new="*4")["revision"]
    assert r("call", params={"size": 3})["value"] == 12
    with pytest.raises(RuntimeError):
        r("put", expected=rev2, source="def bad(")
    assert r("call", params={"size": 3})["cache_hit"]
    assert r("call", revision=rev, params={"size": 3})["value"] == 6
    assert len(r("versions")["versions"]) == 2
    r("activate", revision=rev, expected=rev2)
    result = r("call", params={}, guarded=True)
    assert not result["ok"] and result["rolled_back"]


def test_resume(tmp_path):
    from conftest import run_host

    with run_host(tmp_path) as c:
        c.call("history", dict(action="checkpoint", label="base"))
        c.call("history", dict(action="branch", label="alt"))
        c.call("execute", dict(steps=[dict(op="primitive", kind="cube", name="Persist")]))
        a = c.call("history", dict(action="checkpoint", label="restart"))
        c.call("recipe", dict(action="put", name="Cross", source="def build(params):return 17"))
    with run_host(tmp_path) as c:
        assert c.call("recipe", dict(action="call", name="Cross"))["value"] == 17

        def h(**kw):
            return c.call("history", kw)

        b = h(action="resume", session=a["session"], confirm=True)
        assert b["session"] != a["session"] and b["head"] == a["head"]
        assert b["branches"] == a["branches"]
        assert h(action="log", session=a["session"])["count"] > 0
        assert c.call("inspect", dict(names=["Persist"]))["total"] == 1
        assert h(action="undo", confirm=True)["redo"] == 1
        assert c.call("inspect", dict(names=["Persist"]))["total"] == 0


def test_hot_disk(blender):
    from pathlib import Path

    def r(**kw):
        return blender.call("recipe", dict(name="Hot", **kw))

    first = r(action="put", source="def build(params): return 1")["revision"]
    path = Path(r(action="list")["folder"]) / "Hot.py"
    path.write_text("def build(params): return 2")
    assert r(action="call")["value"] == 2
    with pytest.raises(RuntimeError, match="changed"):
        r(action="put", source="def build(params):return 3", expected=first)
    path.write_text("syntax error!")
    with pytest.raises(RuntimeError):
        r(action="call")
    assert r(action="call", revision=first)["value"] == 1


def test_readonly_tools(blender):
    from bme_mcp.client import Client
    from pathlib import Path

    c = Client(Path(blender.info["output_dir"]).parent / "readonly.json")
    for method, params in [
        ("recipe", {"action": "list"}),
        ("history", {}),
        ("review", dict(names=["A"])),
        ("viewport", {}),
    ]:
        with pytest.raises(RuntimeError, match="Enable"):
            c.call(method, params)


def test_rollback_from_edit_mode(blender):
    s = "def build(params):\n    bpy.ops.mesh.primitive_cube_add()\n    bpy.context.object.name='FailedMesh'\n    bpy.ops.object.mode_set(mode='EDIT')\n    raise ValueError('invalid geometry')"
    blender.call("recipe", dict(action="put", name="Fail", source=s))
    result = blender.call("recipe", dict(action="call", name="Fail", guarded=True))
    assert result["rolled_back"], result
    assert not blender.call("inspect", dict(names=["FailedMesh"]))["objects"]


def test_damaged_checkpoint(blender):
    from pathlib import Path

    cp = blender.call("history", {"action": "checkpoint", "label": "corruption test"})
    path = Path(cp["storage"]) / (cp["head"] + ".blend")
    data = path.read_bytes()
    try:
        path.write_bytes(data[:64])
        with pytest.raises(RuntimeError, match="damaged"):
            blender.call("history", dict(action="restore", version=cp["head"], confirm=True))
        assert blender.call("history")["head"] == cp["head"]
    finally:
        path.write_bytes(data)
