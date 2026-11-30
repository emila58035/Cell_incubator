"""Single-camera capture, interval scheduling and image upload API."""

from __future__ import annotations

import asyncio
import math
import os
import re
import sqlite3
import time
import uuid
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import Any, Callable, Iterator, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field, ValidationError
from starlette.requests import ClientDisconnect


class CaptureUpdate(BaseModel):
    task_id: str
    status: Literal["capturing", "uploading", "failed"]
    reason: str | None = Field(default=None, max_length=512)


CaptureLightPattern = Literal["UP", "DOWN", "LEFT", "RIGHT", "FULL",
                              "WHITE_UP", "WHITE_DOWN", "WHITE_LEFT", "WHITE_RIGHT"]


class ScheduleUpdate(BaseModel):
    enabled: bool = Field(strict=True)
    interval_s: int = Field(default=600, ge=1, strict=True)
    mode: Literal["ordinary", "dpc"] | None = None
    full_light: bool | None = Field(default=None, strict=True)
    light_pattern: CaptureLightPattern | None = None
    dpc_color: Literal["green", "white"] | None = None


class RunRequest(BaseModel):
    mode: Literal["ordinary", "dpc"]
    full_light: bool = Field(default=False, strict=True)
    light_pattern: CaptureLightPattern | None = None
    dpc_color: Literal["green", "white"] = "green"


DPC_PATTERNS = ("UP", "DOWN", "LEFT", "RIGHT")
WHITE_DPC_PATTERNS = tuple("WHITE_" + pattern for pattern in DPC_PATTERNS)


class PhotoDelete(BaseModel):
    photo_ids: list[str] = Field(min_length=1, max_length=100)


class CameraAPI:
    def __init__(
        self,
        database: Callable[[], sqlite3.Connection],
        authenticate: Callable[..., str],
        websocket_authenticate: Callable[[WebSocket], str | None],
        photos_dir: Path,
        capture_light: Callable[..., Any],
        lighting_status: Callable[[], dict[str, Any]],
        wall_clock: Callable[[], float] = time.time,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self.database = database
        self.wall_clock = wall_clock
        self.monotonic = monotonic
        self.capture_light = capture_light
        self.lighting_status = lighting_status
        self.lighting_task: asyncio.Task | None = None
        self.lighting_run_id: str | None = None
        self.device_id = os.environ.get("INCUBATOR_CAMERA_ID", "camera-001")
        self.photos_dir = photos_dir
        # Development defaults; tune these with the eventual camera hardware.
        self.heartbeat_timeout_s = int(os.environ.get("INCUBATOR_CAMERA_OFFLINE_S", "45"))
        self.max_upload_bytes = int(os.environ.get("INCUBATOR_CAMERA_MAX_BYTES", str(16 * 1024 * 1024)))
        self.task_timeout_s = float(os.environ.get("INCUBATOR_CAMERA_TASK_TIMEOUT_S", "120"))
        self.socket: WebSocket | None = None
        self.last_seen = 0.0
        self.ready = False
        self.device_busy = False
        self.active_task_id: str | None = None
        self.active_deadline: float | None = None
        self.upload_task_id: str | None = None
        self.schedule_enabled = False
        self.schedule_mode = "ordinary"
        self.schedule_light_pattern: str | None = None
        self.schedule_dpc_color = "green"
        self.interval_s = 600
        self.next_due: float | None = None
        self.worker: asyncio.Task | None = None

        self.router = APIRouter()
        self.router.add_api_websocket_route("/api/v1/camera-stream", self.stream)
        self.router.add_api_route("/api/v1/camera/status", self.status, methods=["GET"])
        self.router.add_api_route("/api/v1/camera/runs", self.start_run, methods=["POST"], status_code=201)
        self.router.add_api_route("/api/v1/camera/runs/{run_id}", self.run_result, methods=["GET"])
        self.router.add_api_route("/api/v1/camera/gallery", self.gallery, methods=["GET"])
        self.router.add_api_route("/api/v1/camera/dpc", self.start_dpc, methods=["POST"])
        self.router.add_api_route("/api/v1/camera/dpc/{sequence_id}", self.dpc_result, methods=["GET"])
        self.router.add_api_route("/api/v1/camera/ordinary", self.ordinary_capture, methods=["POST"])
        self.router.add_api_route("/api/v1/camera/schedule", self.schedule, methods=["GET"])
        self.router.add_api_route("/api/v1/camera/schedule", self.update_schedule, methods=["PUT"])
        self.router.add_api_route(
            "/api/v1/camera/captures", self.capture, methods=["POST"], status_code=201,
        )
        self.router.add_api_route(
            "/api/v1/camera/captures/{task_id}", self.task, methods=["GET"],
        )
        self.router.add_api_route(
            "/api/v1/camera/photos", self.photos, methods=["GET"],
        )
        self.router.add_api_route(
            "/api/v1/camera/photos/latest", self.latest_photo, methods=["GET"],
        )
        self.router.add_api_route(
            "/api/v1/camera/photos/delete", self.delete_photos, methods=["POST"],
        )
        self.router.add_api_route(
            "/api/v1/camera/photos/{photo_id}", self.photo, methods=["GET"],
        )
        self.router.add_api_route(
            "/api/v1/camera/photos/{photo_id}/file", self.photo_file, methods=["GET"],
        )

        @self.router.post("/api/v1/camera/captures/{task_id}/image", status_code=201)
        async def upload_image(
            task_id: str,
            request: Request,
            captured_at: float = Query(gt=0, le=253402300799),
            device_id: str = Depends(authenticate),
        ) -> dict[str, Any]:
            return await self.upload(task_id, request, captured_at, device_id)

        self.websocket_authenticate = websocket_authenticate

    @contextmanager
    def connection(self) -> Iterator[sqlite3.Connection]:
        conn = self.database()
        try:
            yield conn
        finally:
            conn.close()

    def online(self) -> bool:
        return self.socket is not None and self.monotonic() - self.last_seen <= self.heartbeat_timeout_s

    async def start(self) -> None:
        with self.connection() as conn, conn:
            now = self.wall_clock()
            conn.execute(
                "UPDATE camera_captures SET status = 'failed', finished_at = ?, reason = 'server_restarted' "
                "WHERE status IN ('pending', 'capturing', 'uploading')",
                (now,),
            )
            columns = {row[1] for row in conn.execute("PRAGMA table_info(camera_captures)")}
            for name, declaration in (("dpc_sequence_id", "TEXT"), ("dpc_step", "INTEGER"),
                                      ("light_pattern", "TEXT"), ("run_id", "TEXT")):
                if name not in columns:
                    conn.execute(f"ALTER TABLE camera_captures ADD COLUMN {name} {declaration}")
            conn.execute("CREATE TABLE IF NOT EXISTS dpc_sequences (sequence_id TEXT PRIMARY KEY, status TEXT NOT NULL, created_at REAL NOT NULL, finished_at REAL, reason TEXT)")
            conn.execute("CREATE TABLE IF NOT EXISTS camera_runs (run_id TEXT PRIMARY KEY, source TEXT NOT NULL, "
                         "mode TEXT NOT NULL, status TEXT NOT NULL, created_at REAL NOT NULL, finished_at REAL, reason TEXT)")
            columns = {row[1] for row in conn.execute("PRAGMA table_info(camera_runs)")}
            if "dpc_color" not in columns:
                conn.execute("ALTER TABLE camera_runs ADD COLUMN dpc_color TEXT")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_camera_captures_run ON camera_captures(run_id)")
            columns = {row[1] for row in conn.execute("PRAGMA table_info(camera_schedule)")}
            if "mode" not in columns:
                conn.execute("ALTER TABLE camera_schedule ADD COLUMN mode TEXT NOT NULL DEFAULT 'ordinary'")
            if "full_light" not in columns:
                conn.execute("ALTER TABLE camera_schedule ADD COLUMN full_light INTEGER NOT NULL DEFAULT 0")
            if "dpc_color" not in columns:
                conn.execute("ALTER TABLE camera_schedule ADD COLUMN dpc_color TEXT NOT NULL DEFAULT 'green'")
            if "light_pattern" not in columns:
                conn.execute("ALTER TABLE camera_schedule ADD COLUMN light_pattern TEXT")
                conn.execute("UPDATE camera_schedule SET light_pattern = 'FULL' WHERE full_light = 1")
            conn.execute("INSERT OR IGNORE INTO camera_runs (run_id, source, mode, status, created_at, finished_at, reason) "
                         "SELECT sequence_id, 'manual', 'dpc', status, created_at, finished_at, reason FROM dpc_sequences")
            conn.execute("INSERT OR IGNORE INTO camera_runs (run_id, source, mode, status, created_at, finished_at, reason) "
                         "SELECT task_id, source, 'ordinary', status, "
                         "created_at, finished_at, reason FROM camera_captures WHERE run_id IS NULL "
                         "AND dpc_sequence_id IS NULL AND source IN ('manual', 'scheduled')")
            conn.execute("UPDATE camera_captures SET run_id = COALESCE(dpc_sequence_id, task_id) WHERE run_id IS NULL")
            conn.execute("UPDATE camera_runs SET dpc_color='green' WHERE mode='dpc' AND dpc_color IS NULL")
            conn.execute("UPDATE camera_runs SET status='failed', finished_at=?, reason='server_restarted' "
                         "WHERE status='running'", (now,))
            row = conn.execute("SELECT enabled, interval_s, mode, light_pattern, dpc_color FROM camera_schedule WHERE id = 1").fetchone()
        self.schedule_enabled = bool(row["enabled"])
        self.interval_s = row["interval_s"]
        self.schedule_mode = row["mode"]
        self.schedule_light_pattern = row["light_pattern"]
        self.schedule_dpc_color = row["dpc_color"]
        if self.photos_dir.is_dir():
            for partial in self.photos_dir.glob("*.part"):
                partial.unlink()
        # Restored schedules try once at startup, even if the camera is not connected yet.
        if self.schedule_enabled:
            self.next_due = self.monotonic()
            await self.tick()
        self.worker = asyncio.create_task(self.run(), name="camera-scheduler")

    async def stop(self) -> None:
        if self.worker is not None:
            self.worker.cancel()
            with suppress(asyncio.CancelledError):
                await self.worker
            self.worker = None
        if self.lighting_task is not None and not self.lighting_task.done():
            self.lighting_task.cancel()
            with suppress(asyncio.CancelledError):
                await self.lighting_task

    async def run(self) -> None:
        while True:
            await asyncio.sleep(0.25)
            await self.tick()

    async def tick(self) -> None:
        now = self.monotonic()
        if self.active_task_id is not None and self.active_deadline is not None and now >= self.active_deadline:
            self.fail(self.active_task_id, "capture_timeout")
        if self.socket is not None and not self.online():
            if self.active_task_id is not None:
                self.fail(self.active_task_id, "camera_offline")
            socket = self.socket
            self.socket = None
            self.ready = False
            self.device_busy = False
            await socket.close(code=1000, reason="camera heartbeat timeout")
        if self.schedule_enabled and self.next_due is not None and now >= self.next_due:
            # Keep the original phase, but collapse missed intervals to one attempt.
            intervals = int((now - self.next_due) // self.interval_s) + 1
            self.next_due += intervals * self.interval_s
            await self.begin_run("scheduled", self.schedule_mode, self.schedule_light_pattern, self.schedule_dpc_color)

    async def schedule(self) -> dict[str, Any]:
        return {
            "enabled": self.schedule_enabled,
            "interval_s": self.interval_s,
            "mode": self.schedule_mode,
            "full_light": self.schedule_light_pattern == "FULL",
            "light_pattern": self.schedule_light_pattern,
            "dpc_color": self.schedule_dpc_color,
            "next_capture_at": (
                self.wall_clock() + self.next_due - self.monotonic()
                if self.next_due is not None else None
            ),
            "scheduler_running": self.worker is not None and not self.worker.done(),
        }

    async def update_schedule(self, payload: ScheduleUpdate) -> dict[str, Any]:
        was_enabled = self.schedule_enabled
        changed_interval = payload.interval_s != self.interval_s
        mode = payload.mode if payload.mode is not None else self.schedule_mode
        light_pattern = self.schedule_light_pattern
        if "light_pattern" in payload.model_fields_set:
            light_pattern = payload.light_pattern
        elif payload.full_light is not None:
            light_pattern = "FULL" if payload.full_light else None
        dpc_color = payload.dpc_color if payload.dpc_color is not None else self.schedule_dpc_color
        with self.connection() as conn, conn:
            conn.execute(
                "UPDATE camera_schedule SET enabled = ?, interval_s = ?, mode = ?, full_light = ?, light_pattern = ?, dpc_color = ? WHERE id = 1",
                (int(payload.enabled), payload.interval_s, mode, int(light_pattern == "FULL"), light_pattern, dpc_color),
            )
        self.schedule_enabled = payload.enabled
        self.interval_s = payload.interval_s
        self.schedule_mode = mode
        self.schedule_light_pattern = light_pattern
        self.schedule_dpc_color = dpc_color
        if not payload.enabled:
            self.next_due = None
        elif not was_enabled:
            self.next_due = self.monotonic() + self.interval_s
            await self.begin_run("scheduled", self.schedule_mode, self.schedule_light_pattern, self.schedule_dpc_color)
        elif changed_interval:
            self.next_due = self.monotonic() + self.interval_s
        return await self.schedule()

    async def status(self) -> dict[str, Any]:
        with self.connection() as conn:
            latest = conn.execute(
                "SELECT * FROM camera_captures ORDER BY created_at DESC, task_id DESC LIMIT 1"
            ).fetchone()
            recent = {}
            for source in ("manual", "scheduled"):
                row = conn.execute(
                    "SELECT * FROM camera_captures WHERE source = ? "
                    "ORDER BY created_at DESC, task_id DESC LIMIT 1", (source,),
                ).fetchone()
                recent[source] = dict(row) if row else None
            last_success = conn.execute(
                "SELECT finished_at FROM camera_runs WHERE source = 'scheduled' AND status = 'completed' "
                "ORDER BY finished_at DESC LIMIT 1"
            ).fetchone()
            active = conn.execute(
                "SELECT * FROM camera_captures WHERE task_id = ?", (self.active_task_id,),
            ).fetchone()
            current_run_id = self.lighting_run_id or (active["run_id"] if active else None)
            current_run = self.describe_run(conn, conn.execute(
                "SELECT * FROM camera_runs WHERE run_id = ?", (current_run_id,),
            ).fetchone())
            latest_run = self.describe_run(conn, conn.execute(
                "SELECT * FROM camera_runs ORDER BY created_at DESC, run_id DESC LIMIT 1"
            ).fetchone())
            scheduled_run = conn.execute(
                "SELECT * FROM camera_runs WHERE source='scheduled' ORDER BY created_at DESC, run_id DESC LIMIT 1"
            ).fetchone()
        return {
            "server_ts": self.wall_clock(),
            "device_id": self.device_id,
            "online": self.online(),
            "ready": self.online() and self.ready,
            "busy": self.device_busy or self.upload_task_id is not None or current_run is not None,
            "current_task_id": self.active_task_id,
            "current_task": dict(active) if active else None,
            "schedule": await self.schedule(),
            "latest_task": dict(latest) if latest else None,
            "latest_manual_task": recent["manual"],
            "latest_scheduled_task": recent["scheduled"],
            "last_scheduled_success_at": last_success["finished_at"] if last_success else None,
            "lighting": self.lighting_status(),
            "current_run": current_run,
            "latest_run": latest_run,
            "latest_scheduled_run": dict(scheduled_run) if scheduled_run else None,
        }

    async def task(self, task_id: str) -> dict[str, Any]:
        with self.connection() as conn:
            row = conn.execute("SELECT * FROM camera_captures WHERE task_id = ?", (task_id,)).fetchone()
        if row is None:
            raise HTTPException(404, "capture not found")
        return dict(row)

    def fail(self, task_id: str, reason: str) -> None:
        with self.connection() as conn, conn:
            conn.execute(
                "UPDATE camera_captures SET status = 'failed', finished_at = ?, reason = ? "
                "WHERE task_id = ? AND status IN ('pending', 'capturing', 'uploading')",
                (self.wall_clock(), reason, task_id),
            )
            conn.execute("UPDATE camera_runs SET status='failed', finished_at=?, reason=? "
                         "WHERE run_id=? AND run_id IS NOT ? AND status='running'",
                         (self.wall_clock(), reason, task_id, self.lighting_run_id))
        if self.active_task_id == task_id:
            self.active_task_id = None
            self.active_deadline = None

    def check_camera(self) -> str | None:
        if not self.online():
            return "camera_offline"
        if not self.ready:
            return "camera_not_ready"
        if self.device_busy or self.active_task_id is not None or self.upload_task_id is not None:
            return "camera_busy"
        return None

    @staticmethod
    def require_dashboard(request: Request) -> None:
        if request.headers.get("x-requested-with") != "dashboard":
            raise HTTPException(403, "missing control request header")

    async def begin_run(self, source: Literal["manual", "scheduled"], mode: str,
                        light_pattern: str | None = None, dpc_color: str = "green") -> str:
        run_id = str(uuid.uuid4())
        reason = self.check_camera()
        if self.lighting_run_id is not None and reason is None:
            reason = "camera_busy"
        now = self.wall_clock()
        status = ("skipped" if source == "scheduled" else "failed") if reason else "running"
        with self.connection() as conn, conn:
            conn.execute("INSERT INTO camera_runs (run_id, source, mode, dpc_color, status, created_at, finished_at, reason) "
                         "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                         (run_id, source, mode, dpc_color if mode == "dpc" else None,
                          status, now, now if reason else None, reason))
            if mode == "ordinary":
                conn.execute(
                    "INSERT INTO camera_captures (task_id, device_id, source, status, created_at, finished_at, reason, run_id, light_pattern) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (run_id, self.device_id, source, status if reason else "pending",
                     now, now if reason else None, reason, run_id, light_pattern),
                )
        if reason:
            if source == "manual":
                raise HTTPException(503 if reason == "camera_offline" else 409,
                                    {"run_id": run_id, "task_id": run_id if mode == "ordinary" else None, "reason": reason})
            return run_id

        if mode == "dpc" or light_pattern is not None:
            self.lighting_run_id = run_id
            self.lighting_task = asyncio.create_task(self.run_with_lighting(run_id, mode, dpc_color, light_pattern))
        elif not await self.dispatch_frame(run_id) and source == "manual":
            raise HTTPException(503, {"run_id": run_id, "task_id": run_id, "reason": "camera_disconnected"})
        return run_id

    async def dispatch_frame(self, task_id: str) -> bool:
        self.active_task_id = task_id
        self.active_deadline = self.monotonic() + self.task_timeout_s
        self.device_busy = True
        socket = self.socket
        try:
            await socket.send_json({"type": "capture", "task_id": task_id})
        except (RuntimeError, OSError, WebSocketDisconnect):
            self.fail(task_id, "camera_disconnected")
            if self.socket is socket:
                self.socket = None
                self.ready = False
                self.device_busy = False
            return False
        return True

    async def start_run(self, payload: RunRequest, request: Request) -> dict[str, Any]:
        self.require_dashboard(request)
        light_pattern = payload.light_pattern if "light_pattern" in payload.model_fields_set else (
            "FULL" if payload.full_light else None)
        return await self.run_result(await self.begin_run("manual", payload.mode, light_pattern, payload.dpc_color))

    async def capture(self) -> dict[str, Any]:
        return await self.task(await self.begin_run("manual", "ordinary"))

    async def ordinary_capture(self, request: Request) -> dict[str, Any]:
        self.require_dashboard(request)
        return await self.capture()

    async def start_dpc(self, request: Request) -> dict[str, Any]:
        self.require_dashboard(request)
        run_id = await self.begin_run("manual", "dpc")
        return {"sequence_id": run_id, "status": "running"}

    async def run_with_lighting(self, run_id: str, mode: str, dpc_color: str, light_pattern: str | None) -> None:
        reason = None
        patterns = DPC_PATTERNS if mode == "dpc" else (light_pattern,)
        if mode == "dpc" and dpc_color == "white":
            patterns = WHITE_DPC_PATTERNS
        task_id = run_id if mode == "ordinary" else None
        camera_socket = self.socket
        lease_s = min(3600, math.ceil(self.task_timeout_s) + self.heartbeat_timeout_s + 15)
        capture_brightness = None
        try:
            for step, pattern in enumerate(patterns):
                actual_brightness = await self.capture_light("begin" if step == 0 else "step", run_id, pattern, lease_s)
                if step == 0:
                    capture_brightness = actual_brightness
                elif actual_brightness != capture_brightness:
                    raise RuntimeError("lighting_state_mismatch")
                camera_issue = self.check_camera()
                if camera_issue or self.socket is not camera_socket:
                    raise RuntimeError(camera_issue or "camera_disconnected")
                if mode == "dpc":
                    task_id = str(uuid.uuid4())
                    with self.connection() as conn, conn:
                        conn.execute(
                            "INSERT INTO camera_captures (task_id, device_id, source, status, created_at, "
                            "dpc_sequence_id, dpc_step, light_pattern, run_id) VALUES (?, ?, 'dpc', 'pending', ?, ?, ?, ?, ?)",
                            (task_id, self.device_id, self.wall_clock(), run_id, step, pattern, run_id),
                        )
                if not await self.dispatch_frame(task_id):
                    raise RuntimeError("camera_disconnected")
                while True:
                    frame = await self.task(task_id)
                    if frame["status"] == "completed":
                        break
                    if frame["status"] == "failed":
                        raise RuntimeError(frame["reason"])
                    lighting = self.lighting_status()
                    if not lighting["online"]:
                        raise RuntimeError("lighting_offline")
                    if lighting["run_id"] != run_id:
                        raise RuntimeError("capture_light_expired")
                    await asyncio.sleep(0.05)
                if step + 1 < len(patterns):
                    await self.wait_camera_idle(camera_socket)
        except asyncio.CancelledError:
            reason = "server_restarted"
            raise
        except Exception as exc:
            reason = str(exc)[:512] or "capture_failed"
        finally:
            if reason and task_id:
                self.fail(task_id, reason)
            try:
                await self.capture_light("end", run_id, None, lease_s)
            except RuntimeError as exc:
                reason = reason or str(exc)[:512] or "lighting_restore_failed"
            with self.connection() as conn, conn:
                conn.execute("UPDATE camera_runs SET status=?, finished_at=?, reason=? WHERE run_id=?",
                             ("failed" if reason else "completed", self.wall_clock(), reason, run_id))
            self.lighting_run_id = None

    async def wait_camera_idle(self, camera_socket: WebSocket) -> None:
        deadline = self.monotonic() + self.heartbeat_timeout_s
        while self.socket is camera_socket and self.online():
            if not self.device_busy and self.upload_task_id is None:
                return
            if self.monotonic() >= deadline:
                raise RuntimeError("camera_not_ready")
            await asyncio.sleep(0.05)
        raise RuntimeError("camera_disconnected")

    def describe_run(self, conn: sqlite3.Connection, run: sqlite3.Row | None) -> dict[str, Any] | None:
        if run is None:
            return None
        rows = conn.execute(
            "SELECT c.task_id, c.dpc_step AS step, c.light_pattern AS pattern, c.status AS capture_status, "
            "c.reason, p.photo_id, p.captured_at, p.filename FROM camera_captures c "
            "LEFT JOIN camera_photos p ON p.task_id=c.task_id WHERE c.run_id=? ORDER BY c.dpc_step",
            (run["run_id"],),
        ).fetchall()
        steps = [{**dict(row), "file_url": None if row["photo_id"] is None else
                  f"/api/v1/camera/photos/{row['photo_id']}/file"} for row in rows]
        return {**dict(run), "steps": steps, "completed_count": sum(
            step["capture_status"] == "completed" for step in steps
        )}

    async def run_result(self, run_id: str) -> dict[str, Any]:
        with self.connection() as conn:
            row = conn.execute("SELECT * FROM camera_runs WHERE run_id=?", (run_id,)).fetchone()
            result = self.describe_run(conn, row)
        if result is None:
            raise HTTPException(404, "capture run not found")
        return result

    async def dpc_result(self, sequence_id: str) -> dict[str, Any]:
        result = await self.run_result(sequence_id)
        if result["mode"] != "dpc":
            raise HTTPException(404, "DPC sequence not found")
        return {**result, "sequence_id": sequence_id, "reconstruction": None}

    async def stream(self, websocket: WebSocket) -> None:
        if self.websocket_authenticate(websocket) != self.device_id:
            await websocket.close(code=1008, reason="invalid camera bearer token")
            return
        # One connection owns the physical camera; disconnect is required before reconnect.
        if self.socket is not None and self.online():
            await websocket.close(code=1008, reason="camera already connected")
            return
        if self.active_task_id is not None:
            self.fail(self.active_task_id, "camera_disconnected")
        old = self.socket
        self.socket = websocket
        self.ready = False
        self.device_busy = False
        self.last_seen = self.monotonic()
        await websocket.accept()
        if old is not None:
            await old.close(code=1000, reason="stale camera connection")
        try:
            await websocket.send_json({"type": "connected", "device_id": self.device_id})
            while True:
                try:
                    message = await websocket.receive_json()
                    if not isinstance(message, dict):
                        raise ValueError
                except ValueError:
                    await websocket.send_json({"type": "error", "reason": "invalid_json"})
                    continue
                if self.socket is not websocket:
                    break
                self.last_seen = self.monotonic()
                kind = message.get("type")
                if kind in {"hello", "heartbeat"}:
                    if not isinstance(message.get("busy"), bool):
                        await websocket.send_json({"type": "error", "reason": "busy_must_be_boolean"})
                        continue
                    self.ready = True
                    self.device_busy = message["busy"] or self.active_task_id is not None
                    await websocket.send_json({"type": f"{kind}_ack", "server_ts": self.wall_clock()})
                elif kind == "capture_status":
                    try:
                        update = CaptureUpdate.model_validate(message)
                    except ValidationError:
                        await websocket.send_json({"type": "error", "reason": "invalid_capture_status"})
                        continue
                    if update.task_id != self.active_task_id:
                        await websocket.send_json({"type": "error", "reason": "capture_not_active"})
                        continue
                    current = await self.task(update.task_id)
                    transitions = {
                        "pending": {"capturing", "failed"},
                        "capturing": {"uploading", "failed"},
                        "uploading": {"failed"},
                    }
                    if update.status not in transitions.get(current["status"], set()):
                        await websocket.send_json({"type": "error", "reason": "invalid_capture_transition"})
                        continue
                    if update.status == "failed":
                        self.fail(update.task_id, update.reason or "camera_failed")
                    else:
                        with self.connection() as conn, conn:
                            conn.execute(
                                "UPDATE camera_captures SET status = ? WHERE task_id = ?",
                                (update.status, update.task_id),
                            )
                    await websocket.send_json({
                        "type": "capture_status_ack", "task_id": update.task_id, "status": update.status,
                    })
                else:
                    await websocket.send_json({"type": "error", "reason": "unknown_message_type"})
        except WebSocketDisconnect:
            pass
        finally:
            if self.socket is websocket:
                self.socket = None
                self.ready = False
                self.device_busy = False
                if self.active_task_id is not None:
                    self.fail(self.active_task_id, "camera_disconnected")

    async def upload(
        self, task_id: str, request: Request, captured_at: float, device_id: str,
    ) -> dict[str, Any]:
        if device_id != self.device_id:
            raise HTTPException(403, "camera token required")
        task = await self.task(task_id)
        if task["device_id"] != device_id:
            raise HTTPException(403, "capture belongs to another device")
        if task["status"] != "uploading" or task_id != self.active_task_id:
            raise HTTPException(409, "capture is not awaiting an image")
        if self.upload_task_id is not None:
            raise HTTPException(409, "image upload already in progress")
        media_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
        formats = {"image/jpeg": ("jpg", b"\xff\xd8\xff"), "image/png": ("png", b"\x89PNG\r\n\x1a\n")}
        if media_type not in formats:
            self.fail(task_id, "unsupported_image_type")
            raise HTTPException(415, "use image/jpeg or image/png")
        extension, signature = formats[media_type]
        safe_device_id = re.sub(r"[^A-Za-z0-9_-]", "_", device_id)
        filename = f"{safe_device_id}-{int(captured_at * 1000)}-{task_id}.{extension}"
        destination = self.photos_dir / filename
        partial = self.photos_dir / f"{task_id}.part"
        self.upload_task_id = task_id
        saved = False
        try:
            self.photos_dir.mkdir(parents=True, exist_ok=True)
            remaining = max(0, self.active_deadline - self.monotonic())
            await asyncio.wait_for(self.write_image(request, partial), timeout=remaining)
            with partial.open("rb") as image:
                if image.read(len(signature)) != signature:
                    raise HTTPException(400, "image header does not match content type")
            current = await self.task(task_id)
            if current["status"] != "uploading" or self.active_task_id != task_id:
                raise HTTPException(409, "capture ended before upload completed")
            if current["light_pattern"] is not None:
                lighting = self.lighting_status()
                if not lighting["online"] or lighting["run_id"] != current["run_id"]:
                    raise HTTPException(409, "lighting_lost")
            partial.replace(destination)
            photo_id = str(uuid.uuid4())
            with self.connection() as conn, conn:
                conn.execute(
                    "INSERT INTO camera_photos (photo_id, task_id, captured_at, filename) VALUES (?, ?, ?, ?)",
                    (photo_id, task_id, captured_at, filename),
                )
                conn.execute(
                    "UPDATE camera_captures SET status = 'completed', finished_at = ? WHERE task_id = ?",
                    (self.wall_clock(), task_id),
                )
                conn.execute("UPDATE camera_runs SET status='completed', finished_at=? "
                             "WHERE run_id=? AND run_id IS NOT ? AND status='running'",
                             (self.wall_clock(), task_id, self.lighting_run_id))
            saved = True
            self.active_task_id = None
            self.active_deadline = None
            return await self.photo(photo_id)
        except asyncio.TimeoutError:
            self.fail(task_id, "capture_timeout")
            raise HTTPException(408, "capture timeout")
        except HTTPException as exc:
            self.fail(task_id, str(exc.detail))
            raise
        except ClientDisconnect:
            self.fail(task_id, "upload_interrupted")
            raise HTTPException(400, "upload interrupted")
        except (OSError, sqlite3.Error):
            self.fail(task_id, "image_storage_failed")
            raise HTTPException(500, "image storage failed")
        finally:
            self.upload_task_id = None
            partial.unlink(missing_ok=True)
            if not saved:
                destination.unlink(missing_ok=True)

    async def write_image(self, request: Request, partial: Path) -> None:
        size = 0
        with partial.open("wb") as target:
            async for chunk in request.stream():
                size += len(chunk)
                if size > self.max_upload_bytes:
                    raise HTTPException(413, "image exceeds configured upload limit")
                target.write(chunk)

    @staticmethod
    def photo_info(row: sqlite3.Row) -> dict[str, Any]:
        return {**dict(row), "file_url": f"/api/v1/camera/photos/{row['photo_id']}/file"}

    async def photos(
        self, page: int = Query(default=1, ge=1), page_size: int = Query(default=12, ge=1, le=100),
    ) -> dict[str, Any]:
        with self.connection() as conn:
            total = conn.execute("SELECT COUNT(*) FROM camera_photos").fetchone()[0]
            rows = conn.execute(
                "SELECT * FROM camera_photos ORDER BY captured_at DESC, photo_id DESC LIMIT ? OFFSET ?",
                (page_size, (page - 1) * page_size),
            ).fetchall()
        return {"items": [self.photo_info(row) for row in rows], "total": total,
                "page": page, "page_size": page_size}

    async def latest_photo(self) -> dict[str, Any] | None:
        with self.connection() as conn:
            row = conn.execute(
                "SELECT * FROM camera_photos ORDER BY captured_at DESC, photo_id DESC LIMIT 1"
            ).fetchone()
        return self.photo_info(row) if row else None

    async def gallery(self, page: int = Query(default=1, ge=1),
                      page_size: int = Query(default=12, ge=1, le=25)) -> dict[str, Any]:
        groups = ("SELECT COALESCE(c.run_id, c.dpc_sequence_id, p.task_id) AS run_id, "
                  "MAX(p.captured_at) AS last_photo_at FROM camera_photos p "
                  "LEFT JOIN camera_captures c ON c.task_id=p.task_id GROUP BY 1")
        items = []
        with self.connection() as conn:
            total = conn.execute(f"SELECT COUNT(*) FROM ({groups})").fetchone()[0]
            rows = conn.execute(f"SELECT g.*, r.mode, r.dpc_color, r.source, r.status, r.created_at FROM ({groups}) g "
                                "LEFT JOIN camera_runs r USING (run_id) "
                                "ORDER BY g.last_photo_at DESC, g.run_id DESC LIMIT ? OFFSET ?",
                                (page_size, (page - 1) * page_size)).fetchall()
            for group in rows:
                photos = conn.execute(
                    "SELECT p.*, c.light_pattern AS pattern FROM camera_photos p "
                    "LEFT JOIN camera_captures c ON c.task_id=p.task_id "
                    "WHERE COALESCE(c.run_id, c.dpc_sequence_id, p.task_id)=? ORDER BY c.dpc_step, p.captured_at",
                    (group["run_id"],),
                ).fetchall()
                items.append({**dict(group), "photos": [self.photo_info(photo) for photo in photos]})
        return {"items": items, "total": total, "page": page, "page_size": page_size}

    async def delete_photos(self, payload: PhotoDelete) -> dict[str, Any]:
        deleted, failed = [], []
        for photo_id in dict.fromkeys(payload.photo_ids):
            with self.connection() as conn:
                row = conn.execute("SELECT * FROM camera_photos WHERE photo_id = ?", (photo_id,)).fetchone()
                if row is None:
                    failed.append({"photo_id": photo_id, "reason": "photo_not_found"})
                    continue
                try:
                    (self.photos_dir / row["filename"]).unlink(missing_ok=True)
                    with conn:
                        conn.execute("DELETE FROM camera_photos WHERE photo_id = ?", (photo_id,))
                        conn.execute("DELETE FROM camera_captures WHERE task_id = ? AND run_id IS NULL",
                                     (row["task_id"],))
                except (OSError, sqlite3.Error):
                    failed.append({"photo_id": photo_id, "reason": "photo_delete_failed"})
                    continue
                deleted.append(photo_id)
        return {"deleted": deleted, "failed": failed}

    async def photo(self, photo_id: str) -> dict[str, Any]:
        with self.connection() as conn:
            row = conn.execute("SELECT * FROM camera_photos WHERE photo_id = ?", (photo_id,)).fetchone()
            if row is None:
                raise HTTPException(404, "photo not found")
            # One incubator: use the dashboard's first device, excluding the independent camera.
            device = conn.execute(
                "SELECT device_id FROM devices WHERE device_id != ? ORDER BY device_id LIMIT 1",
                (self.device_id,),
            ).fetchone()
            environment = None
            if device:
                environment = conn.execute(
                    "SELECT recv_ts, temperature, temperature_ok, humidity, humidity_ok, "
                    "co2, co2_ok, co2_available FROM telemetry WHERE device_id = ? "
                    "AND recv_ts BETWEEN ? AND ? ORDER BY ABS(recv_ts - ?), recv_ts, id DESC LIMIT 1",
                    (device["device_id"], row["captured_at"] - 30, row["captured_at"] + 30, row["captured_at"]),
                ).fetchone()
        return {**self.photo_info(row), "environment": dict(environment) if environment else None}

    async def photo_file(self, photo_id: str, download: bool = False) -> FileResponse:
        photo = await self.photo(photo_id)
        path = self.photos_dir / photo["filename"]
        if not path.is_file():
            raise HTTPException(404, "photo file not found")
        return FileResponse(
            path, filename=path.name,
            content_disposition_type="attachment" if download else "inline",
        )
