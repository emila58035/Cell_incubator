#!/usr/bin/env python3
"""Browser integration check; needs playwright and an installed Chromium browser.

python server/tests/test_dashboard_browser.py --browser-executable <path> --output <dir>
Uses a temporary database and a simulated WebSocket device, never real equipment.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright
from websockets.sync.client import connect

parser = argparse.ArgumentParser()
parser.add_argument("--browser-executable")
parser.add_argument("--output", default=tempfile.mkdtemp(prefix="incubator-browser-images-"))
args = parser.parse_args()
output = Path(args.output)
output.mkdir(parents=True, exist_ok=True)
root = Path(__file__).resolve().parents[1]
sandbox = Path(tempfile.mkdtemp(prefix="incubator-browser-"))
with socket.socket() as probe:
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
base = f"http://127.0.0.1:{port}"
token = "test-only-" + "f" * 54
(sandbox / "devices.json").write_text(json.dumps({"browser-device": {"token": token, "label": "培养箱 1 号"}}), encoding="utf-8")
conn = sqlite3.connect(sandbox / "data.db")
conn.executescript((root / "schema.sql").read_text(encoding="utf-8"))
now = int(time.time())
conn.execute("INSERT INTO devices(device_id, first_seen, last_seen, fw_version) VALUES ('browser-device', ?, ?, 'browser-test')", (now - 604800, now))
conn.executemany(
    "INSERT INTO telemetry(device_id, recv_ts, temperature, humidity, co2, target_temperature) VALUES ('browser-device', ?, ?, ?, ?, 37)",
    [(now - (60480 - i) * 10 + 60, 37 + math.sin(i / 150) * .25, 55 + math.sin(i / 220) * 3,
      100000 if i == 12345 else 51000 + round(math.sin(i / 450) * 2500)) for i in range(60474)],
)
conn.commit()
conn.close()
env = os.environ.copy()
env.update(INCUBATOR_DB=str(sandbox / "data.db"), INCUBATOR_DEVICES=str(sandbox / "devices.json"), INCUBATOR_STATIC=str(root / "static"))
log = (sandbox / "server.log").open("wb")
server = subprocess.Popen([sys.executable, "-m", "uvicorn", "app:app", "--host", "127.0.0.1", "--port", str(port)], cwd=root, env=env, stdout=log, stderr=log)
stop = threading.Event()
ready = threading.Event()
commands = []
device_errors = []
sample = {"device_id": "browser-device", "temperature":37.02, "temperature_ok":True, "humidity":55.3, "humidity_ok":True,
          "co2":51000, "co2_ok":True, "co2_available":True, "target_temperature":37.0, "heater_on":True, "heater_pwm":128,
          "light":False, "light_pct":0, "light_set_pct":100, "light_pattern":"UP", "fan":True, "fan_pct":60, "valve_enabled":True, "valve":False,
          "rssi":-57, "heap_int":120000, "firmware_version":"browser-test"}


def simulated_device():
    try:
        with connect(base.replace("http:", "ws:") + "/api/v1/device-stream", additional_headers={"Authorization": "Bearer " + token}) as ws:
            assert json.loads(ws.recv())["type"] == "connected"
            ws.send(json.dumps({"type":"hello", "light_controls_v2":True}))
            assert json.loads(ws.recv())["type"] == "hello_ack"
            ws.send(json.dumps({"type":"telemetry", **sample}))
            ready.set()
            while not stop.is_set():
                try:
                    message = json.loads(ws.recv(timeout=.2))
                except TimeoutError:
                    continue
                if message.get("type") != "command":
                    continue
                command, params = message["command"], message["params"]
                commands.append(message)
                if command == "set_temperature":
                    sample["target_temperature"] = params["value"]
                elif command == "set_light":
                    sample["light"] = params["enabled"] and params.get("brightness", 100) > 0
                    sample["light_pct"] = sample["light_set_pct"] if sample["light"] else 0
                elif command == "set_light_brightness":
                    sample["light_set_pct"] = params["value"]
                    sample["light_pct"] = params["value"] if sample["light"] else 0
                elif command == "set_light_pattern":
                    sample["light_pattern"] = params["pattern"]
                elif command == "set_fan":
                    sample["fan_pct"] = params.get("power", 100) if params["enabled"] else 0
                    sample["fan"] = sample["fan_pct"] > 0
                elif command == "set_heater":
                    sample["heater_on"] = params["enabled"]
                    if not params["enabled"]:
                        sample["heater_pwm"] = 0
                else:
                    sample["valve_enabled"] = params["enabled"]
                control_state = {key: sample[key] for key in ("target_temperature", "heater_on", "heater_pwm",
                                 "light", "light_pct", "light_set_pct", "light_pattern", "fan", "fan_pct", "valve_enabled", "valve")}
                ws.send(json.dumps({"type":"command_ack", "command_id":message["command_id"],
                                    "status":"applied", "control_state":control_state}))
    except Exception as exc:
        device_errors.append(repr(exc))
        ready.set()


try:
    deadline = time.time() + 30
    while time.time() < deadline:
        try:
            urllib.request.urlopen(base + "/healthz", timeout=1).close()
            break
        except OSError:
            if server.poll() is not None:
                raise RuntimeError((sandbox / "server.log").read_text())
            time.sleep(.1)
    thread = threading.Thread(target=simulated_device, daemon=True)
    thread.start()
    assert ready.wait(10) and not device_errors, device_errors
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=args.browser_executable, headless=True)
        context = browser.new_context(viewport={"width":1440, "height":1000}, accept_downloads=True)
        page = context.new_page()
        errors = []
        history_requests = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.on("request", lambda request: history_requests.append(request.url) if "/history?" in request.url else None)
        page.goto(base)
        page.wait_for_function("state.history && !state.loading && state.latest.ws_connected")
        assert page.locator("#connection").inner_text() == "远控已连接"
        assert page.locator("#fanValue").inner_text() == "60"
        assert page.locator("#fanPowerInput").input_value() == "60"
        assert page.locator(".camera-preview a[href='/camera.html']").count() == 2
        lighting = {"device_id": "browser-device", "locked": True}
        page.route("**/api/v1/camera/lighting", lambda route: route.fulfill(json=lighting))
        page.wait_for_function("document.getElementById('lightToggle').disabled")
        assert page.locator("#lightPatternSelect").is_disabled()
        assert page.locator("#lightBrightnessRange").is_disabled()
        assert page.locator("#lightState").inner_text() == "拍照占用"
        assert page.locator("#heaterToggle").is_enabled()
        lighting["locked"] = False
        page.wait_for_function("!document.getElementById('lightToggle').disabled")
        assert page.locator("#lightPatternSelect").is_enabled()
        page.unroute("**/api/v1/camera/lighting")
        page.locator("[data-hours='168']").click()
        page.wait_for_function("state.hours === 168 && state.history && !state.loading")
        count = page.evaluate("state.history.points.length")
        assert count >= 60475, count
        assert page.evaluate("state.history.points.some(p => p.co2 === 100000)")
        assert page.evaluate("document.getElementById('chartHumidity')._plot.points.length") == count
        assert page.evaluate("charts[2].min === 0 && charts[2].max === 100000")
        before = len(history_requests)
        page.evaluate("loadHistory()")
        page.wait_for_function("!state.loading")
        assert len(history_requests) - before == 1, "incremental refresh reloaded all pages"
        assert "cursor=" in history_requests[-1]
        start_time = time.perf_counter()
        page.evaluate("drawCharts()")
        render_ms = (time.perf_counter() - start_time) * 1000
        canvas = page.locator("#chartTemp")
        canvas.scroll_into_view_if_needed()
        box = canvas.bounding_box()
        page.mouse.move(box["x"] + box["width"] * .55, box["y"] + 80)
        assert page.locator(".tooltip:visible").count() == 3, page.evaluate("charts.map(c => ({plot:!!document.getElementById(c.id)._plot, points:document.getElementById(c.id)._plot?.points.length, tooltip:document.getElementById(c.id).parentElement.querySelector('.tooltip').style.display}))")
        page.mouse.move(box["x"] + 160, box["y"] + 80)
        page.mouse.down()
        page.mouse.move(box["x"] + 480, box["y"] + 80, steps=10)
        page.mouse.up()
        assert page.evaluate("state.zoom !== null")
        assert page.evaluate("new Set(charts.map(c => document.getElementById(c.id)._plot.from)).size") == 1
        with page.expect_download() as download_info:
            page.locator("#downloadCsv").click()
        download = download_info.value
        assert "from_ts=" in download.url and "to_ts=" in download.url
        download.save_as(output / "zoom-export.csv")
        page.locator("#resetZoom").click()
        assert page.evaluate("state.zoom === null")
        stale_sample = page.evaluate("state.latest")
        page.locator("#temperatureInput").fill("38.5")
        page.evaluate("refresh()")
        page.wait_for_function("!state.refreshing")
        assert page.locator("#temperatureInput").input_value() == "38.5"
        page.locator("#temperatureForm button").click()
        page.wait_for_function("document.getElementById('heaterStatus').textContent.includes('设备已执行')")
        assert commands[-1]["command"] == "set_temperature" and commands[-1]["params"]["value"] == 38.5
        assert page.locator("#targetTemperature").text_content() == "38.5"
        page.evaluate("sample => renderLatest(sample)", stale_sample)
        assert page.locator("#targetTemperature").text_content() == "38.5"
        command_count = len(commands)
        page.evaluate("renderLatest({...state.latest, light_controls_v2:false})")
        assert page.locator("#lightBrightnessForm").is_hidden()
        assert page.locator("#whiteLightPatterns").is_disabled()
        page.evaluate("refresh()")
        page.wait_for_function("state.latest.light_controls_v2")
        page.locator("#lightPatternSelect").select_option("WHITE_LEFT")
        page.evaluate("refresh()")
        page.wait_for_function("!state.refreshing")
        assert page.locator("#lightPatternSelect").input_value() == "WHITE_LEFT"
        assert len(commands) == command_count
        page.locator("#lightPatternForm button").click()
        page.wait_for_function("document.getElementById('lightValue').textContent === '白左'")
        assert commands[-1]["command"] == "set_light_pattern" and commands[-1]["params"] == {"pattern":"WHITE_LEFT"}
        assert page.evaluate("!state.dirty.has('lightPattern')")
        command_count = len(commands)
        page.locator("#lightBrightnessRange").fill("40")
        assert page.locator("#lightBrightnessValue").inner_text() == "40%"
        assert len(commands) == command_count
        page.locator("#lightBrightnessForm button").click()
        page.wait_for_function("state.latest.light_set_pct === 40")
        assert sample["light_pct"] == 0
        page.locator("#lightToggle").click()
        page.wait_for_function("document.getElementById('lightToggle').textContent === '关闭照明'")
        assert sample["light"] is True and sample["light_pct"] == 40
        for power in (0, 5, 60, 100):
            command_count = len(commands)
            page.locator("#fanPowerInput").fill(str(power))
            assert page.locator("#fanPowerRange").input_value() == str(power)
            page.evaluate("refresh()")
            page.wait_for_function("!state.refreshing")
            assert page.locator("#fanPowerInput").input_value() == str(power)
            assert len(commands) == command_count, "editing fan power sent a command before apply"
            page.locator("#fanPowerForm button").click()
            page.wait_for_function(f"!state.busy.has('fan') && state.latest.fan_pct === {power}")
            assert commands[-1]["params"] == {"enabled":power > 0, "power":power}
            assert sample["fan"] == (power > 0)
            assert page.locator("#fanValue").inner_text() == str(power)
        page.locator("#fanPowerRange").fill("35")
        assert page.locator("#fanPowerInput").input_value() == "35"
        page.locator("#fanPowerForm button").click()
        page.wait_for_function("!state.busy.has('fan') && state.latest.fan_pct === 35")
        assert commands[-1]["params"] == {"enabled":True, "power":35}
        command_count = len(commands)
        page.locator("#fanPowerInput").fill("101")
        page.locator("#fanPowerForm button").click()
        assert not page.locator("#fanPowerInput").evaluate("el => el.checkValidity()")
        assert len(commands) == command_count
        page.locator("#fanPowerInput").fill("35")
        for group, command in [("fan","set_fan"),("valve","set_valve_enabled"),("heater","set_heater")]:
            page.locator("#" + group + "Toggle").click()
            page.wait_for_function(f"document.getElementById('{group}Status').textContent.includes('设备已执行')")
            assert commands[-1]["command"] == command
        assert page.locator("#heaterPower").text_content() == "0"
        assert page.locator("#valveActual").text_content() == "实际阀门：关闭"
        page.locator("#customToggle").click()
        page.locator("#fromTime").fill(time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(now - 7200)))
        page.locator("#toTime").fill(time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(now - 3600)))
        page.locator("#customForm button").click()
        page.wait_for_function("state.custom !== null && state.history && !state.loading")
        assert page.evaluate("state.history.points.every(p => p.recv_ts >= state.custom[0] && p.recv_ts <= state.custom[1])")
        page.locator("[data-hours='24']").click()
        page.wait_for_function("state.hours === 24 && state.history && !state.loading")
        page.evaluate("setTheme('light')")
        page.screenshot(path=str(output / "dashboard-desktop-light.png"), full_page=True)
        page.locator("#themeToggle").click()
        page.screenshot(path=str(output / "dashboard-desktop-dark.png"), full_page=True)
        page.reload()
        page.wait_for_function("state.history && !state.loading")
        assert page.evaluate("document.documentElement.dataset.theme") == "dark"
        mobile_context = browser.new_context(viewport={"width":390,"height":844}, is_mobile=True, has_touch=True, device_scale_factor=2)
        mobile = mobile_context.new_page()
        mobile.on("pageerror", lambda error: errors.append(str(error)))
        mobile.goto(base)
        mobile.wait_for_function("state.history && !state.loading")
        mobile.locator("[data-hours='168']").click()
        mobile.wait_for_function("state.hours === 168 && state.history && !state.loading")
        assert mobile.evaluate("document.documentElement.scrollWidth <= window.innerWidth"), "mobile horizontal overflow"
        mobile.locator("#chartHumidity").tap(position={"x":200,"y":80})
        assert mobile.locator(".tooltip:visible").count() == 3
        mobile.locator("#zoomIn").click()
        assert mobile.evaluate("state.zoom !== null")
        mobile.screenshot(path=str(output / "dashboard-mobile-light.png"), full_page=True)
        mobile.locator("#themeToggle").click()
        mobile.screenshot(path=str(output / "dashboard-mobile-dark.png"), full_page=True)
        mobile.set_viewport_size({"width":320,"height":720})
        mobile.evaluate("renderLatest({...state.latest, co2:100000})")
        assert mobile.evaluate("document.documentElement.scrollWidth <= window.innerWidth"), "small mobile horizontal overflow"
        page.evaluate("renderLatest({...state.latest, online:true, ws_connected:false})")
        assert page.locator("#connection").inner_text() == "仅数据上报"
        assert page.locator("#heaterToggle").is_disabled()
        assert page.locator("#fanPowerInput").is_disabled()
        assert page.locator("#fanPowerRange").is_disabled()
        assert page.locator("#fanPowerForm button").is_disabled()
        page.evaluate("state.dirty.delete('fanPower'); renderLatest({...state.latest, online:true, ws_connected:true, fan_pct:null, fan:true})")
        assert page.locator("#fanValue").inner_text() == "--"
        assert page.locator("#fanPowerInput").input_value() == "100"
        assert not errors, errors
        browser.close()
        print(f"BROWSER CHECKS PASSED; {count} raw points; desktop redraw {render_ms:.1f} ms; images: {output}")
finally:
    stop.set()
    server.terminate()
    try:
        server.wait(timeout=10)
    except subprocess.TimeoutExpired:
        server.kill()
    log.close()
