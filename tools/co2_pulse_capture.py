"""Capture a real-sensor co2_pulse_test run; send exactly one pulse command."""

import argparse
import csv
from pathlib import Path
import re
import time

import serial


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", required=True, help="UART0 / CH340K port")
    parser.add_argument("--output", required=True, help="Output prefix for .log and .csv")
    parser.add_argument("--pulse-ms", type=int, choices=(50, 100), default=100)
    args = parser.parse_args()
    prefix = Path(args.output)
    prefix.parent.mkdir(parents=True, exist_ok=True)
    connection = serial.Serial()
    connection.port = args.port
    connection.baudrate = 115200
    connection.timeout = 0.5
    connection.dtr = False
    connection.rts = False
    started = time.monotonic()
    ready_at = None
    sent_at = None
    closed_at = None
    request_ms = 0
    baseline = []
    print(f"Listening on {args.port}; waiting for test firmware banner", flush=True)
    with connection, prefix.with_suffix(".log").open("w", encoding="utf-8") as log:
        with prefix.with_suffix(".csv").open("w", newline="", encoding="utf-8") as data:
            writer = csv.writer(data)
            writer.writerow(["host_elapsed_s", "device_ms", "co2_ppm", "phase"])
            while time.monotonic() - started < 600:
                line = connection.readline().decode(errors="replace").strip()
                now = time.monotonic()
                if line:
                    log.write(f"{now - started:.3f} {line}\n")
                    log.flush()
                if "[CO2TEST] AUTO disabled" in line:
                    if ready_at is not None:
                        raise RuntimeError("Device restarted during experiment")
                    ready_at = now
                request = re.search(r"Measurement request sent at (\d+) ms", line)
                if request:
                    request_ms = int(request[1])
                reading = re.search(r"Reading OK: (\d+) ppm, elapsed=(\d+) ms", line)
                if reading and ready_at is not None:
                    ppm = int(reading[1])
                    phase = "baseline" if sent_at is None else "response"
                    writer.writerow([f"{now - started:.3f}", request_ms + int(reading[2]), ppm, phase])
                    data.flush()
                    print(f"{now - started:.1f}s {phase}: {ppm} ppm", flush=True)
                    if sent_at is None:
                        baseline.append(ppm)
                        if now - ready_at >= 30 and len(baseline) >= 5:
                            if max(baseline[-5:]) - min(baseline[-5:]) > 100:
                                raise RuntimeError("Baseline is changing; no pulse sent")
                            if ppm >= 50000:
                                raise RuntimeError("CO2 already at stop threshold; no pulse sent")
                            command = b"p" if args.pulse_ms == 100 else b"s"
                            connection.write(command)
                            connection.flush()
                            sent_at = now
                            log.write(f"{now - started:.3f} HOST SENT {command.decode()} (once)\n")
                            print(f"Sent one {args.pulse_ms} ms pulse command", flush=True)
                if "[CO2TEST]" in line:
                    print(line, flush=True)
                if "[CO2TEST] REJECT" in line:
                    raise RuntimeError("Firmware rejected pulse")
                if "[CO2TEST] CLOSE" in line:
                    closed_at = now
                if sent_at is not None and closed_at is None and now - sent_at > 3:
                    connection.write(b"x")
                    raise RuntimeError("Missing close acknowledgement; abort sent")
                if closed_at is not None and now - closed_at >= 300:
                    print(f"Completed; results: {prefix}.csv and {prefix}.log", flush=True)
                    return
            raise RuntimeError("Timed out waiting for experiment to complete")


if __name__ == "__main__":
    main()
