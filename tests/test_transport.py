"""Exercise the real socket poller without requiring a Blender installation."""

import importlib.util
import json
import socket
from pathlib import Path
from types import SimpleNamespace

import pytest

from bme_mcp.client import Client


@pytest.fixture
def transport():
    path = Path(__file__).resolve().parents[1] / "addon/enhanced_blender/transport.py"
    spec = importlib.util.spec_from_file_location("test_bridge", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def bridge(tmp_path, transport):
    engine = SimpleNamespace(output_dir=tmp_path, calls=[])

    def dispatch(method, params):
        engine.calls.append(method)
        return params

    engine.dispatch = dispatch
    server = transport.Server(engine, tmp_path / "connection.json")
    try:
        yield server
    finally:
        server.close()
    assert not server.descriptor.exists()


def test_payload_eviction_does_not_replay(transport, bridge, monkeypatch):
    monkeypatch.setattr(transport, "REPLAY_BYTES", 140)

    def call(i, text):
        return json.loads(
            bridge.handle(dict(token=bridge.token, id=str(i), method="edit", params={"text": text}))
        )

    for i in range(128):
        assert call(i, "x" * 60)["ok"]
        assert bridge.cache_bytes <= transport.REPLAY_BYTES
    assert "evicted" in call(0, "x" * 60)["error"]
    assert "reused" in call(0, "other")["error"]
    assert call(127, "x" * 60)["ok"]
    assert len(bridge.engine.calls) == 128
    call(128, "new")
    assert len(bridge.receipts) == 128 and "0" not in bridge.receipts


def test_oversize_result_is_explicit_and_remembered(bridge):
    def large(method, params):
        bridge.engine.calls.append(method)
        return "a" * (2 * 1024 * 1024)

    bridge.engine.dispatch = large
    msg = dict(token=bridge.token, id="one", method="big")
    result = bridge.handle(msg)
    assert b"2 MiB" in result and not json.loads(result)["ok"]
    assert bridge.handle(msg) == result and bridge.engine.calls == ["big"]


def test_busy_blender_does_not_expire_other_peers(transport, bridge):
    clock = [0.0]
    transport.time = SimpleNamespace(monotonic=lambda: clock[0])

    def render(method, params):
        clock[0] += 30
        return method

    bridge.engine.dispatch = render
    address = bridge.socket.getsockname()
    with (
        socket.create_connection(address, timeout=2) as first,
        socket.create_connection(address, timeout=2) as second,
    ):
        for conn, method in [(first, "render"), (second, "inspect")]:
            conn.sendall(transport.encode(dict(id=method, method=method, token=bridge.token)))
        for _ in range(3):
            bridge.poll()
        assert json.loads(first.recv(4096))["result"] == "render"
        assert json.loads(second.recv(4096))["result"] == "inspect"


def test_utf8_and_local_limits(transport, bridge):
    assert transport.encode("渲染") == ('"渲染"\n').encode()
    client = Client(bridge.descriptor)
    with pytest.raises(ValueError, match="timeout"):
        client.call("inspect", timeout=0)
    with pytest.raises(ValueError, match="request_id"):
        client.call("inspect", request_id="")
    with pytest.raises(ValueError, match="Invalid image"):
        client.image_path("../file.png")
