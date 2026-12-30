import json
import re
from pathlib import Path

from bme_mcp.images import sheet


def test_documented_inputs(blender, tmp_path):
    root = Path(__file__).resolve().parents[1]
    text = (root / "docs/API.md").read_text(encoding="utf-8")
    samples = [json.loads(s) for s in re.findall(r"```json\n(.*?)\n```", text, re.S)]
    assert len(samples) == 2
    rev = None
    baseline = None
    client = blender

    def move(name):
        return client.call("inspect", dict(names=[name]))["objects"][0]["scale"]

    # test_views uses the same names in a separate test
    for group in samples:
        for row in group:
            method, args = row["name"], row["arguments"]
            if method == "diff":
                now = move("Clasp")
                if baseline:
                    assert now != baseline
                baseline = now
                continue
            if "expected" in args:
                args["expected"] = rev
            response = client.call(method, args)
            assert response.get("ok", True), response
            if method == "review":
                blocks = sheet(client, response["frames"])
                assert len(blocks) == 3
                (tmp_path / "overview.png").write_bytes(blocks[1].data)
            if method == "recipe":
                rev = response["revision"]
    assert move("Clasp") == [0.13, 0.06, 0.13]
    client.call("execute", dict(steps=[dict(op="delete", names=["Book", "Clasp"], confirm=True)]))


def test_operation_reference(blender):
    root = Path(__file__).resolve().parents[1]
    ops = {name: blender.call("discover", dict(operation=name)) for name in blender.call("discover")}
    (root / "artifacts/operations.json").write_text(
        json.dumps(ops, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    assert "recipe" in ops
