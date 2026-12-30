from PIL import Image


def test_views(blender):
    steps = [
        dict(op="primitive", name="Book", kind="cube", scale=[1, 0.1, 1.5]),
        dict(op="primitive", name="Clasp", kind="sphere", location=[1, -0.1, 0], scale=[0.13] * 3),
    ]
    assert blender.call("execute", dict(steps=steps))["ok"]
    before = blender.call("inspect")
    frames = blender.call("review", dict(names=["Book", "Clasp"], size=192, detail=["@smallest"], hd=512))[
        "frames"
    ]
    assert len(frames) == 4
    assert frames[-1]["detail"] == ["Clasp"]
    assert frames[-1]["span"] < frames[0]["span"]
    for f in frames:
        with Image.open(blender.image_path(f["file"])) as img:
            assert img.size == (f["size"],) * 2
            x, y, r, b = img.getchannel("A").getbbox()
            assert min(x, y) > 0 and max(r, b) < img.width
    assert blender.call("inspect") == before

    state = blender.call("viewport", dict(names=["Book"], view="front", zoom=2, yaw=12))
    assert state["interactive"] is False
    assert state["distance"] > 0
    assert blender.call("viewport", dict(zoom=2))["distance"] < state["distance"]
    for names, count in [(["Book"], 1), (["Book", "Clasp"], 2)]:
        assert (
            len(
                blender.call(
                    "review", dict(names=names, views=["front", "front"], size=128, hd=256, detail=["@auto"])
                )["frames"]
            )
            == count
        )
