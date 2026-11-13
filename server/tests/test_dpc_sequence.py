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
import urllib.request

import websockets

SERVER_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SERVER_DIR.parent / "camera"))
from simulator import SimulatedCamera

CAMERA_TOKEN = "c" * 64
DEVICE_TOKEN = "e" * 64


async def run(base: str, root: Path) -> None:
    stream = base.replace("http://", "ws://") + "/api/v1/device-stream"
    async with websockets.connect(stream, additional_headers={"Authorization": f"Bearer {DEVICE_TOKEN}"}) as esp:
        await esp.recv()
        await esp.send(json.dumps({"type": "hello"}))
        await esp.recv()

        async def receive_patterns():
            patterns = []
            while len(patterns) < 4:
                command = json.loads(await asyncio.wait_for(esp.recv(), 5))
                assert command["command"] == "set_light_pattern"
                pattern = command["params"]["pattern"]
                patterns.append(pattern)
                await esp.send(json.dumps({
                    "type": "command_ack", "command_id": command["command_id"], "status": "applied",
                }))
            return patterns

        image = root / "input.png"
        image.write_bytes(bytes.fromhex("89504e470d0a1a0a0000000000000000000000000000000000000000"))
        camera = SimulatedCamera(base, CAMERA_TOKEN, image, root / "camera-temp", capture_delay_s=0.03)
        camera_task = asyncio.create_task(camera.run())
        try:
            deadline = time.monotonic() + 8
            while True:
                try:
                    with urllib.request.urlopen(base + "/api/v1/camera/status", timeout=1) as response:
                        if json.load(response)["ready"]:
                            break
                except OSError:
                    pass
                if time.monotonic() > deadline:
                    raise AssertionError("camera simulator did not become ready")
                await asyncio.sleep(0.05)

            patterns_task = asyncio.create_task(receive_patterns())
            request = urllib.request.Request(
                base + "/api/v1/camera/dpc", method="POST", data=b"{}",
                headers={"Content-Type": "application/json", "X-Requested-With": "dashboard"},
            )
            with urllib.request.urlopen(request, timeout=3) as response:
                sequence_id = json.load(response)["sequence_id"]
            observed = await patterns_task
            assert observed == ["UP", "DOWN", "LEFT", "RIGHT"], observed

            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                with urllib.request.urlopen(base + f"/api/v1/camera/dpc/{sequence_id}", timeout=2) as response:
                    result = json.load(response)
                if result["status"] in {"completed", "failed"}:
                    break
                await asyncio.sleep(0.05)
            assert result["status"] == "completed", result
            assert [step["pattern"] for step in result["steps"]] == observed
            assert [step["step"] for step in result["steps"]] == [0, 1, 2, 3]
            assert all(step["photo_id"] and step["file_url"] for step in result["steps"])
            assert [step["captured_at"] for step in result["steps"]] == sorted(
                step["captured_at"] for step in result["steps"]
            )
            with closing(sqlite3.connect(root / "data.db")) as conn:
                rows = conn.execute(
                    "SELECT COUNT(*), COUNT(DISTINCT dpc_sequence_id) FROM camera_captures "
                    "WHERE dpc_sequence_id=? AND status='completed'", (sequence_id,),
                ).fetchone()
            assert rows == (4, 1), rows
            print("DPC SEQUENCE CHECK PASSED (4 ordered patterns, 4 grouped originals)")
        finally:
            camera_task.cancel()
            await asyncio.gather(camera_task, return_exceptions=True)


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="incubator-dpc-test-") as name:
        root = Path(name)
        database = root / "data.db"
        with closing(sqlite3.connect(database)) as conn:
            conn.executescript((SERVER_DIR / "schema.sql").read_text(encoding="utf-8"))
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
                asyncio.run(run(base, root))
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
