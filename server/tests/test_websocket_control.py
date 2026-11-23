#!/usr/bin/env python3
"""Small WebSocket command-path check for the local server."""

from __future__ import annotations

import asyncio
import json
import os
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.request
import urllib.error
from pathlib import Path

import websockets

SERVER_DIR = Path(__file__).resolve().parents[1]
SANDBOX = Path(tempfile.mkdtemp(prefix="incubator-ws-test-"))
DB_PATH = SANDBOX / "data.db"
TOKENS_PATH = SANDBOX / "devices.json"
with socket.socket() as probe:
    probe.bind(("127.0.0.1", 0))
    PORT = probe.getsockname()[1]
TOKEN = "t" * 64
TOKENS_PATH.write_text(json.dumps({"incubator-001": {"token": TOKEN}}), encoding="utf-8")
conn = sqlite3.connect(DB_PATH)
schema = (SERVER_DIR / "schema.sql").read_text(encoding="utf-8")
conn.executescript(schema.replace("  ack_state_json TEXT,\n  ack_telemetry_id INTEGER,\n", ""))
conn.commit()
conn.close()

env = os.environ.copy()
env.update({
    "INCUBATOR_DB": str(DB_PATH),
    "INCUBATOR_DEVICES": str(TOKENS_PATH),
    "INCUBATOR_STATIC": str(SERVER_DIR / "static"),
})
server = subprocess.Popen(
    [sys.executable, "-m", "uvicorn", "app:app", "--host", "127.0.0.1", "--port", str(PORT), "--no-access-log"],
    cwd=SERVER_DIR,
    env=env,
    stdout=subprocess.PIPE,
    stderr=subprocess.PIPE,
)


async def run() -> None:
    deadline = time.monotonic() + 10
    while True:
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{PORT}/healthz", timeout=1).close()
            break
        except OSError:
            if server.poll() is not None:
                raise RuntimeError(server.stderr.read().decode(errors="replace"))
            if time.monotonic() >= deadline:
                raise RuntimeError("WebSocket test server did not become ready")
            await asyncio.sleep(0.1)
    headers = {"Authorization": f"Bearer {TOKEN}"}
    async with websockets.connect(
        f"ws://127.0.0.1:{PORT}/api/v1/device-stream", additional_headers=headers
    ) as socket:
        connected = json.loads(await socket.recv())
        assert connected["type"] == "connected"
        await socket.send(json.dumps({"type": "hello"}))
        assert json.loads(await socket.recv())["type"] == "hello_ack"

        latest_url = f"http://127.0.0.1:{PORT}/api/v1/devices/incubator-001/latest"
        controls = {
            "target_temperature": 37, "heater_on": True, "heater_pwm": 128,
            "light": False, "light_pct": 0, "light_pattern": "UP", "fan": False,
            "fan_pct": 0, "valve_enabled": True, "valve": False,
        }

        async def publish_sample() -> None:
            await socket.send(json.dumps({"type": "telemetry", "device_id": "incubator-001", **controls}))
            await socket.send(json.dumps({"type": "heartbeat"}))
            assert json.loads(await socket.recv())["type"] == "heartbeat_ack"

        def latest() -> dict:
            with urllib.request.urlopen(latest_url, timeout=5) as response:
                return json.load(response)

        await publish_sample()
        telemetry_id = latest()["id"]

        def request_for(params: dict, command_name: str = "set_fan") -> urllib.request.Request:
            return urllib.request.Request(
                f"http://127.0.0.1:{PORT}/api/v1/devices/incubator-001/commands",
                method="POST",
                data=json.dumps({"command": command_name, "params": params}).encode(),
                headers={"Content-Type": "application/json", "X-Requested-With": "dashboard"},
            )

        cases = [("set_fan", params) for params in (
            {"enabled": True}, {"enabled": False},
            *({"enabled": True, "power": power} for power in (0, 5, 60, 100)),
            {"enabled": False, "power": 60},
        )]
        cases.extend(("set_light_pattern", {"pattern": pattern})
                     for pattern in ("UP", "DOWN", "LEFT", "RIGHT", "FULL"))
        for index, (command_name, params) in enumerate(cases):
            with urllib.request.urlopen(request_for(params, command_name), timeout=5) as response:
                command = json.load(response)
            pushed = json.loads(await socket.recv())
            assert pushed["command_id"] == command["command_id"]
            assert pushed["command"] == command_name
            assert pushed["params"] == params

            ack = {"type": "command_ack", "command_id": command["command_id"], "status": "applied"}
            if index:
                if command_name == "set_light_pattern":
                    controls["light_pattern"] = params["pattern"]
                else:
                    controls["fan_pct"] = params.get("power", 100) if params["enabled"] else 0
                    controls["fan"] = controls["fan_pct"] > 0
                ack["control_state"] = controls
            await socket.send(json.dumps(ack))
            await socket.send(json.dumps({"type": "heartbeat"}))
            assert json.loads(await socket.recv())["type"] == "heartbeat_ack"
            status_request = urllib.request.Request(
                f"http://127.0.0.1:{PORT}/api/v1/devices/incubator-001/commands/{command['command_id']}"
            )
            with urllib.request.urlopen(status_request, timeout=5) as response:
                status = json.load(response)
            assert status["status"] == "applied"
            assert status["control_state"] == (controls if index else None)
            sample = latest()
            assert sample["id"] == telemetry_id
            assert sample["control_ack_ts"] == (status["ack_ts"] if index else None)
            assert all(sample[field] == value for field, value in controls.items())

        controls["light_pattern"] = "DOWN"
        await publish_sample()
        sample = latest()
        assert sample["id"] > telemetry_id
        assert sample["light_pattern"] == "DOWN" and sample["control_ack_ts"] is None

        for power in (-1, 101, True, 1.5, "60", None):
            try:
                urllib.request.urlopen(request_for({"enabled": True, "power": power}), timeout=5)
            except urllib.error.HTTPError as exc:
                assert exc.code == 400
            else:
                raise AssertionError(f"invalid fan power accepted: {power!r}")

        try:
            urllib.request.urlopen(
                request_for({"pattern": "DIAGONAL"}, "set_light_pattern"), timeout=5
            )
        except urllib.error.HTTPError as exc:
            assert exc.code == 400
        else:
            raise AssertionError("invalid light pattern accepted")


try:
    asyncio.run(run())
    print("WEBSOCKET CONTROL CHECK PASSED")
finally:
    server.terminate()
    try:
        server.wait(timeout=5)
    except subprocess.TimeoutExpired:
        server.kill()
