#!/usr/bin/env python3
"""Single JPEG capture, isolated from the client's event loop."""

import argparse
import asyncio
from ctypes import pointer
import json
import os
from pathlib import Path
import sys
import time


class CaptureError(RuntimeError):
    pass


def capture_backend():
    backend = os.environ.get("INCUBATOR_CAMERA_BACKEND", "tucam" if sys.platform == "win32" else "opencv")
    if backend not in ("tucam", "opencv"):
        raise ValueError("INCUBATOR_CAMERA_BACKEND must be tucam or opencv")
    return backend


def capture_once(output, device=0):
    if capture_backend() == "tucam":
        return capture_tucam(output, device)
    return capture_opencv(output, device)


def capture_opencv(output, device):
    import cv2

    camera = cv2.VideoCapture(device)
    try:
        if not camera.isOpened():
            raise CaptureError("cannot open USB camera")
        warmup_until = time.monotonic() + 2.0
        while True:
            ok, frame = camera.read()
            if not ok or frame is None:
                raise CaptureError("cannot read USB camera frame")
            if time.monotonic() >= warmup_until:
                break
        captured_at = time.time()
        if not cv2.imwrite(str(output), frame):
            raise CaptureError("cannot write JPEG image")
        return captured_at
    finally:
        camera.release()


def capture_tucam(output, device):
    import tucam_sdk as tucam

    success = tucam.TUCAMRET.TUCAMRET_SUCCESS
    opened = None
    allocated = False
    started = False
    api_ready = False
    try:
        # The SDK keeps per-camera configuration next to this path.
        config_path = str(Path(output).parent).encode("utf-8")
        init = tucam.TUCAM_INIT(0, config_path)
        result = tucam.TUCAM_Api_Init(pointer(init), 5000)
        if result != success:
            raise CaptureError("cannot initialize TUCam SDK: {}".format(result))
        api_ready = True
        if init.uiCamCount == 0:
            raise CaptureError("no TUCam camera found")

        camera = tucam.TUCAM_OPEN(device, 0)
        result = tucam.TUCAM_Dev_Open(pointer(camera))
        if result != success or not camera.hIdxTUCam:
            raise CaptureError("cannot open TUCam camera: {}".format(result))
        opened = camera.hIdxTUCam

        # Auto exposure would override the fixed 100 ms exposure below.
        tucam.TUCAM_Capa_SetValue(opened, tucam.TUCAM_IDCAPA.TUIDC_ATEXPOSURE.value, 0)
        tucam.TUCAM_Prop_SetValue(opened, tucam.TUCAM_IDPROP.TUIDP_EXPOSURETM.value, 100.0, 0)

        frame = tucam.TUCAM_FRAME()
        frame.pBuffer = 0
        frame.ucFormatGet = tucam.TUFRM_FORMATS.TUFRM_FMT_USUAl.value
        frame.uiRsdSize = 1
        result = tucam.TUCAM_Buf_Alloc(opened, pointer(frame))
        if result != success:
            raise CaptureError("cannot allocate TUCam frame buffer: {}".format(result))
        allocated = True

        result = tucam.TUCAM_Cap_Start(opened, tucam.TUCAM_CAPTURE_MODES.TUCCM_SEQUENCE.value)
        if result != success:
            raise CaptureError("cannot start TUCam capture: {}".format(result))
        started = True

        # Keep frames flowing so the first exposure and readout settle.
        warmup_until = time.monotonic() + 2.0
        while True:
            result = tucam.TUCAM_Buf_WaitForFrame(opened, pointer(frame), 5000)
            if result != success:
                raise CaptureError("cannot read TUCam camera frame: {}".format(result))
            if time.monotonic() >= warmup_until:
                break
        captured_at = time.time()

        save = tucam.TUCAM_FILE_SAVE()
        save.nSaveFmt = tucam.TUIMG_FORMATS.TUFMT_JPG.value
        # The SDK appends the extension itself; give it the base name.
        save.pstrSavePath = str(output.with_suffix("")).encode("utf-8")
        save.pFrame = pointer(frame)
        result = tucam.TUCAM_File_SaveImage(opened, save)
        if result != success:
            raise CaptureError("cannot write JPEG image: {}".format(result))
        return captured_at
    finally:
        if opened is not None:
            if started:
                tucam.TUCAM_Buf_AbortWait(opened)
                tucam.TUCAM_Cap_Stop(opened)
            if allocated:
                tucam.TUCAM_Buf_Release(opened)
            tucam.TUCAM_Dev_Close(opened)
        if api_ready:
            tucam.TUCAM_Api_Uninit()


async def capture_photo(output, device=0, timeout=30):
    """Return the frame's Unix timestamp; remove partial files on failure.

    The caller provides a new .jpg path in its temporary directory and removes
    the successful image after upload. Timeout and cancellation kill and reap
    the worker before returning, so another task may safely open the camera.
    """
    output = Path(output).resolve()
    if capture_backend() == "tucam" and output.suffix.lower() != ".jpg":
        raise ValueError("capture output must be a .jpg path")
    if output.suffix.lower() not in (".jpg", ".jpeg"):
        raise ValueError("capture output must be a JPEG path")
    if timeout <= 0:
        raise ValueError("capture timeout must be positive")
    if output.exists():
        raise ValueError("capture output already exists")

    process = None
    succeeded = False
    try:
        process = await asyncio.create_subprocess_exec(
            sys.executable, str(Path(__file__).resolve()), "--worker",
            "--device", str(device), "--output", str(output),
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )
        try:
            stdout, stderr = await asyncio.wait_for(process.communicate(), timeout)
        except asyncio.TimeoutError:
            raise CaptureError("camera capture timed out after {}s".format(timeout))
        if process.returncode != 0:
            detail = stderr.decode("utf-8", errors="replace").strip()
            raise CaptureError(detail or "camera worker failed")
        captured_at = json.loads(stdout.decode("utf-8"))["captured_at"]
        if not output.is_file() or output.stat().st_size == 0:
            raise CaptureError("camera worker produced no image")
        succeeded = True
        return captured_at
    finally:
        if process is not None and process.returncode is None:
            process.kill()
            await process.communicate()
        if not succeeded and output.exists():
            output.unlink()


def main():
    parser = argparse.ArgumentParser(description="Capture one JPEG without a desktop")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--device", type=int, default=0)
    parser.add_argument("--timeout", type=float, default=30)
    parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    try:
        if args.worker:
            captured_at = capture_once(args.output, args.device)
        else:
            captured_at = asyncio.run(capture_photo(args.output, args.device, args.timeout))
        print(json.dumps({"captured_at": captured_at}), flush=True)
    except Exception as exc:
        print("capture failed: {}".format(exc), file=sys.stderr, flush=True)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
