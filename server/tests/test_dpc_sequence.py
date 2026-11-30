#!/usr/bin/env python3
"""DPC sequence ordering and photo grouping through real HTTP/WebSocket paths."""

from __future__ import annotations

import asyncio
from contextlib import closing
import json
import os
from pathlib import Path
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

import websockets

SERVER_DIR = Path(__file__).resolve().parents[1]

CAMERA_TOKEN = "c" * 64
DEVICE_TOKEN = "e" * 64


async def run(base: str) -> None:
    async def request(path, payload=None, method="GET", expected=200):
        def send():
            req = urllib.request.Request(base + "/api/v1/camera" + path,
                                         method=method, data=None if payload is None else json.dumps(payload).encode(),
                                         headers={"Content-Type": "application/json", "X-Requested-With": "dashboard"})
            try:
                response = urllib.request.urlopen(req, timeout=4)
            except urllib.error.HTTPError as exc:
                response = exc
            with response:
                assert response.code == expected, (path, response.code, response.read())
                return json.load(response)
        return await asyncio.to_thread(send)

    async def receive(websocket, kind):
        message = json.loads(await asyncio.wait_for(websocket.recv(), 4))
        assert message["type"] == kind, message
        return message

    async def no_message(websocket):
        try:
            raise AssertionError(await asyncio.wait_for(websocket.recv(), 0.18))
        except asyncio.TimeoutError:
            pass

    async def heartbeat(camera, busy):
        await camera.send(json.dumps({"type": "heartbeat", "busy": busy}))
        await receive(camera, "heartbeat_ack")

    async def upload(camera, task_id):
        for status in ("capturing", "uploading"):
            await camera.send(json.dumps({"type": "capture_status", "task_id": task_id, "status": status}))
            await receive(camera, "capture_status_ack")

        def send():
            req = urllib.request.Request(
                base + f"/api/v1/camera/captures/{task_id}/image?captured_at={time.time()}",
                method="POST", data=bytes.fromhex("89504e470d0a1a0a0000000000000000000000000000000000000000"),
                headers={"Content-Type": "image/png", "Authorization": f"Bearer {CAMERA_TOKEN}"},
            )
            with urllib.request.urlopen(req, timeout=4) as response:
                assert response.code == 201
                return json.load(response)
        return await asyncio.to_thread(send)

    websocket_base = base.replace("http://", "ws://")
    async with websockets.connect(websocket_base + "/api/v1/camera-stream",
                                  additional_headers={"Authorization": f"Bearer {CAMERA_TOKEN}"}) as camera:
        await receive(camera, "connected")
        await heartbeat(camera, False)

        # The ordinary path works without any lighting controller connection.
        ordinary = await request("/runs", {"mode": "ordinary"}, "POST", 201)
        frame = await receive(camera, "capture")
        await upload(camera, frame["task_id"])
        await heartbeat(camera, False)
        assert (await request(f"/runs/{ordinary['run_id']}"))["completed_count"] == 1

        offline = await request("/runs", {"mode": "ordinary", "full_light": True}, "POST", 201)
        await no_message(camera)
        assert (await request(f"/runs/{offline['run_id']}"))["reason"] == "lighting_offline"

        async with websockets.connect(websocket_base + "/api/v1/device-stream",
                                      additional_headers={"Authorization": f"Bearer {DEVICE_TOKEN}"}) as esp:
            await receive(esp, "connected")
            await esp.send(json.dumps({"type": "hello", "capture_light": True}))
            await receive(esp, "hello_ack")
            assert not (await request("/lighting"))["white_supported"]
            assert await asyncio.to_thread(request_light, base, brightness=40) == 409
            normal_light = {"light": False, "light_pct": 0, "light_pattern": "FULL", "light_set_pct": 40}

            async def ack(command, run_id, pattern, brightness=40):
                state = {"target_temperature": 37, "heater_on": True, "heater_pwm": 0,
                         "fan": False, "fan_pct": 0, "valve_enabled": True, "valve": False}
                light = normal_light if run_id is None else {**normal_light, "light": True, "light_pct": brightness, "light_pattern": pattern}
                await esp.send(json.dumps({"type": "command_ack", "command_id": command["command_id"],
                                           "status": "applied",
                                           "control_state": {**state, **light, "capture_light_run_id": run_id}}))

            async def complete_dpc(run_id, source, color="green"):
                patterns = ["UP", "DOWN", "LEFT", "RIGHT"]
                if color == "white":
                    patterns = ["WHITE_" + pattern for pattern in patterns]
                for step, pattern in enumerate(patterns):
                    command = await receive(esp, "command")
                    assert command["command"] == "capture_light"
                    params = command["params"]
                    assert (params["action"], params["run_id"], params["pattern"]) == (
                        "begin" if step == 0 else "step", run_id, pattern
                    )
                    await no_message(camera)
                    if step == 0:
                        status = await request("/status")
                        assert status["current_run"]["run_id"] == run_id and status["lighting"]["locked"]
                        assert (await request("/lighting"))["locked"]
                        assert (await request("/runs", {"mode": "ordinary"}, "POST", 409))["detail"]["reason"] == "camera_busy"
                        rejected = await asyncio.to_thread(request_light, base)
                        assert rejected == 409
                        assert await asyncio.to_thread(request_light, base, brightness=60) == 409
                    await ack(command, run_id, pattern)
                    frame = await receive(camera, "capture")
                    await upload(camera, frame["task_id"])
                    if step < 3:
                        await no_message(esp)
                    await heartbeat(camera, False)
                end = await receive(esp, "command")
                assert end["params"]["run_id"] == run_id and end["params"]["action"] == "end"
                await ack(end, None, None)
                result = await wait_result(run_id)
                assert result["status"] == "completed" and result["source"] == source, result
                assert result["dpc_color"] == color
                assert [step["pattern"] for step in result["steps"]] == patterns
                assert result["completed_count"] == 4
                assert not (await request("/lighting"))["locked"]
                return result

            async def wait_result(run_id):
                for _ in range(80):
                    result = await request(f"/runs/{run_id}")
                    if result["status"] != "running":
                        return result
                    await asyncio.sleep(0.05)
                raise AssertionError(result)

            async def complete_lit(run_id, source, pattern="FULL", fail=False):
                begin = await receive(esp, "command")
                assert begin["command"] == "capture_light"
                assert (begin["params"]["action"], begin["params"]["pattern"]) == ("begin", pattern)
                assert begin["params"]["run_id"] == run_id
                await no_message(camera)
                assert await asyncio.to_thread(request_light, base) == 409
                await ack(begin, run_id, pattern)
                frame = await receive(camera, "capture")
                if fail:
                    await camera.send(json.dumps({"type": "capture_status", "task_id": frame["task_id"],
                                                  "status": "failed", "reason": "driver_failure"}))
                    await receive(camera, "capture_status_ack")
                else:
                    await upload(camera, frame["task_id"])
                await heartbeat(camera, False)
                end = await receive(esp, "command")
                assert end["params"]["action"] == "end" and end["params"]["run_id"] == run_id
                assert (await request(f"/runs/{run_id}"))["status"] == "running"
                await ack(end, None, None)
                result = await wait_result(run_id)
                assert result["mode"] == "ordinary" and result["source"] == source
                assert [step["pattern"] for step in result["steps"]] == [pattern]
                assert result["status"] == ("failed" if fail else "completed"), result
                assert result["completed_count"] == (0 if fail else 1)
                assert not (await request("/lighting"))["locked"]

            unsupported = await request("/runs", {"mode": "ordinary", "light_pattern": "WHITE_LEFT"}, "POST", 201)
            await no_message(camera)
            end = await receive(esp, "command")
            assert end["params"]["action"] == "end"
            await ack(end, None, None)
            assert (await wait_result(unsupported["run_id"]))["reason"] == "lighting_upgrade_required"
            await esp.send(json.dumps({"type": "hello", "capture_light": True, "light_controls_v2": True}))
            await receive(esp, "hello_ack")
            assert (await request("/lighting"))["white_supported"]
            await request("/runs", {"mode": "ordinary", "light_pattern": "INVALID"}, "POST", 400)
            await request("/schedule", {"enabled": False, "light_pattern": "INVALID"}, "PUT", 400)
            ordinary = await request("/runs", {"mode": "ordinary", "light_pattern": None, "full_light": True}, "POST", 201)
            frame = await receive(camera, "capture")
            await no_message(esp)
            assert await asyncio.to_thread(request_light, base) == 200
            command = await receive(esp, "command")
            assert command["command"] == "set_light_pattern"
            await ack(command, None, None)
            await upload(camera, frame["task_id"])
            await heartbeat(camera, False)
            assert (await wait_result(ordinary["run_id"]))["status"] == "completed"

            full = await request("/runs", {"mode": "ordinary", "full_light": True}, "POST", 201)
            await complete_lit(full["run_id"], "manual", fail=True)
            for pattern in ("UP", "DOWN", "LEFT", "RIGHT", "FULL", "WHITE_UP", "WHITE_DOWN", "WHITE_LEFT", "WHITE_RIGHT"):
                selected = await request("/runs", {"mode": "ordinary", "light_pattern": pattern,
                                                   "full_light": True}, "POST", 201)
                await complete_lit(selected["run_id"], "manual", pattern)
            failed = await request("/runs", {"mode": "ordinary", "light_pattern": "WHITE_RIGHT"}, "POST", 201)
            await complete_lit(failed["run_id"], "manual", "WHITE_RIGHT", fail=True)
            assert (await request("/schedule"))["full_light"] is False
            await request("/schedule", {"enabled": True, "interval_s": 600, "full_light": True}, "PUT")
            full = (await request("/status"))["current_run"]
            await complete_lit(full["run_id"], "scheduled")
            await request("/schedule", {"enabled": False, "interval_s": 600}, "PUT")
            assert (await request("/schedule"))["full_light"] is True
            assert (await request("/schedule"))["light_pattern"] == "FULL"
            await request("/schedule", {"enabled": True, "interval_s": 600,
                                        "light_pattern": "LEFT", "full_light": True}, "PUT")
            selected = (await request("/status"))["current_run"]
            await complete_lit(selected["run_id"], "scheduled", "LEFT")
            saved = await request("/schedule", {"enabled": False, "interval_s": 600}, "PUT")
            assert saved["light_pattern"] == "LEFT" and saved["full_light"] is False
            cleared = await request("/schedule", {"enabled": False, "light_pattern": None, "full_light": True}, "PUT")
            assert cleared["light_pattern"] is None and cleared["full_light"] is False

            manual = await request("/dpc", {}, "POST")
            result = await complete_dpc(manual["sequence_id"], "manual")
            compatibility = await request(f"/dpc/{manual['sequence_id']}")
            assert compatibility["sequence_id"] == result["run_id"] and len(compatibility["steps"]) == 4
            removed = result["steps"][1]["photo_id"]
            assert (await request("/photos/delete", {"photo_ids": [removed]}, "POST"))["deleted"] == [removed]
            group = next(item for item in (await request("/gallery"))["items"] if item["run_id"] == result["run_id"])
            assert [photo["pattern"] for photo in group["photos"]] == ["UP", "LEFT", "RIGHT"]
            assert (await request(f"/runs/{result['run_id']}"))["completed_count"] == 4
            legacy = await request("/dpc/legacy-dpc")
            assert legacy["run_id"] == legacy["sequence_id"] == "legacy-dpc"
            assert legacy["status"] == "completed" and legacy["steps"][0]["photo_id"] == "legacy-original"
            assert legacy["dpc_color"] == "green"

            white = await request("/runs", {"mode": "dpc", "dpc_color": "white"}, "POST", 201)
            await complete_dpc(white["run_id"], "manual", "white")
            assert any(group["dpc_color"] == "white" and group["run_id"] == white["run_id"]
                       for group in (await request("/gallery"))["items"])

            assert (await request("/schedule"))["mode"] == "ordinary"
            assert (await request("/schedule"))["dpc_color"] == "green"
            await request("/schedule", {"enabled": True, "interval_s": 2, "mode": "dpc", "dpc_color": "white"}, "PUT")
            scheduled = (await request("/status"))["current_run"]["run_id"]
            result = await complete_dpc(scheduled, "scheduled", "white")
            assert (await request("/status"))["last_scheduled_success_at"] == result["finished_at"]
            for _ in range(100):
                next_run = (await request("/status"))["current_run"]
                if next_run and next_run["run_id"] != scheduled:
                    break
                await asyncio.sleep(0.05)
            assert next_run and next_run["run_id"] != scheduled
            await request("/schedule", {"enabled": False, "interval_s": 600}, "PUT")
            assert (await request("/schedule"))["mode"] == "dpc"
            assert (await request("/schedule"))["dpc_color"] == "white"
            await complete_dpc(next_run["run_id"], "scheduled", "white")

            failure = await request("/runs", {"mode": "dpc"}, "POST", 201)
            run_id = failure["run_id"]
            first = await receive(esp, "command")
            await ack(first, run_id, "UP")
            frame = await receive(camera, "capture")
            await upload(camera, frame["task_id"])
            await heartbeat(camera, False)
            second = await receive(esp, "command")
            await ack(second, run_id, "DOWN")
            frame = await receive(camera, "capture")
            await camera.send(json.dumps({"type": "capture_status", "task_id": frame["task_id"],
                                          "status": "failed", "reason": "driver_failure"}))
            await receive(camera, "capture_status_ack")
            await heartbeat(camera, False)
            end = await receive(esp, "command")
            assert end["params"]["action"] == "end"
            await ack(end, None, None)
            result = await wait_result(run_id)
            assert result["reason"] == "driver_failure" and result["completed_count"] == 1, result
            await no_message(camera)

            dimmed = await request("/runs", {"mode": "dpc"}, "POST", 201)
            first = await receive(esp, "command")
            await ack(first, dimmed["run_id"], "UP")
            frame = await receive(camera, "capture")
            await upload(camera, frame["task_id"])
            await heartbeat(camera, False)
            second = await receive(esp, "command")
            await ack(second, dimmed["run_id"], "DOWN", brightness=45)
            end = await receive(esp, "command")
            assert end["params"]["action"] == "end"
            await ack(end, None, None)
            result = await wait_result(dimmed["run_id"])
            assert result["reason"] == "lighting_state_mismatch" and result["completed_count"] == 1
            await no_message(camera)

            lost = await request("/runs", {"mode": "dpc"}, "POST", 201)
            first = await receive(esp, "command")
            await ack(first, lost["run_id"], "UP")
            await receive(camera, "capture")
            await esp.close()
            result = await wait_result(lost["run_id"])
            assert result["reason"] == "lighting_offline" and result["completed_count"] == 0, result
            await heartbeat(camera, False)

    print("DPC CHECK PASSED (manual, scheduled, grouping, busy, partial failure and disconnect)")


def request_light(base: str, *, brightness=None) -> int:
    payload = ({"command": "set_light_pattern", "params": {"pattern": "FULL"}} if brightness is None
               else {"command": "set_light_brightness", "params": {"value": brightness}})
    req = urllib.request.Request(
        base + "/api/v1/devices/incubator-001/commands", method="POST",
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json", "X-Requested-With": "dashboard"},
    )
    try:
        with urllib.request.urlopen(req, timeout=4) as response:
            return response.code
    except urllib.error.HTTPError as exc:
        return exc.code


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="incubator-dpc-test-") as name:
        root = Path(name)
        database = root / "data.db"
        with closing(sqlite3.connect(database)) as conn:
            schema = (SERVER_DIR / "schema.sql").read_text(encoding="utf-8")
            schema = schema.replace("  full_light INTEGER NOT NULL DEFAULT 0,\n  light_pattern TEXT,\n",
                                    "  full_light INTEGER NOT NULL DEFAULT 0,\n")
            schema = schema.replace(",\n  run_id TEXT\n", "\n")
            schema = schema.replace("  dpc_color TEXT,\n", "").replace(",\n  dpc_color TEXT NOT NULL DEFAULT 'green'\n", "\n")
            schema = schema.replace(",\n  mode TEXT NOT NULL DEFAULT 'ordinary',\n  full_light INTEGER NOT NULL DEFAULT 0\n", "\n")
            conn.executescript(schema)
            with conn:
                conn.execute("INSERT INTO dpc_sequences VALUES ('legacy-dpc','completed',1,2,NULL)")
                conn.execute("INSERT INTO camera_captures (task_id, device_id, source, status, created_at, finished_at, "
                             "dpc_sequence_id, dpc_step, light_pattern) "
                             "VALUES ('legacy-frame','camera-001','dpc','completed',1,2,'legacy-dpc',0,'UP')")
                conn.execute("INSERT INTO camera_photos VALUES ('legacy-original','legacy-frame',2,'legacy.png')")
        tokens = root / "devices.json"
        tokens.write_text(json.dumps({
            "camera-001": {"token": CAMERA_TOKEN},
            "incubator-001": {"token": DEVICE_TOKEN},
        }), encoding="utf-8")
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        base = f"http://127.0.0.1:{port}"
        env = {**os.environ, "INCUBATOR_DB": str(database), "INCUBATOR_DEVICES": str(tokens),
               "INCUBATOR_CAMERA_ID": "camera-001", "INCUBATOR_CAMERA_PHOTOS": str(root / "photos")}
        with (root / "server.log").open("wb") as log:
            process = subprocess.Popen(
                [sys.executable, "-m", "uvicorn", "app:app", "--host", "127.0.0.1", "--port", str(port)],
                cwd=SERVER_DIR, env=env, stdout=log, stderr=subprocess.STDOUT,
            )
            try:
                deadline = time.monotonic() + 15
                while time.monotonic() < deadline:
                    if process.poll() is not None:
                        raise RuntimeError((root / "server.log").read_text(encoding="utf-8", errors="replace"))
                    try:
                        with urllib.request.urlopen(base + "/healthz", timeout=1):
                            break
                    except OSError:
                        time.sleep(0.1)
                asyncio.run(run(base))
            finally:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)
                time.sleep(0.2)


if __name__ == "__main__":
    main()
