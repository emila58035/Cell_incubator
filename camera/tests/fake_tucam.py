"""Stand-in for the vendor ``tucam_sdk`` module, driven by CAMERA_TEST_MODE.

Tests copy this file next to the capture worker as ``tucam_sdk.py`` so the
worker imports it instead of the real SDK, which needs the camera hardware.
Every event is appended to CAMERA_TEST_LOG to check release and cleanup order.
"""

import ctypes
from ctypes import (
    c_char, c_char_p, c_int32, c_ubyte, c_uint, c_uint32, c_void_p, c_ushort,
    POINTER, Structure,
)
import os
from pathlib import Path
import time


def mode():
    return os.environ.get("CAMERA_TEST_MODE", "success")


frames_waited = 0


def reset():
    global frames_waited
    frames_waited = 0


def log(event):
    path = os.environ.get("CAMERA_TEST_LOG")
    if path:
        with open(path, "a") as handle:
            handle.write(event + "\n")


class TUCAMRET:
    TUCAMRET_SUCCESS = 1
    TUCAMRET_FAILURE = 0x80000000


# The capture code reads .value from these enums, as the vendor binding does.
class _Enum:
    def __init__(self, value):
        self.value = value


class TUCAM_IDCAPA:
    TUIDC_ATEXPOSURE = _Enum(0x03)


class TUCAM_IDPROP:
    TUIDP_EXPOSURETM = _Enum(0x01)


class TUIMG_FORMATS:
    TUFMT_JPG = _Enum(0x08)


class TUFRM_FORMATS:
    TUFRM_FMT_USUAl = _Enum(0x11)


class TUCAM_CAPTURE_MODES:
    TUCCM_SEQUENCE = _Enum(0x00)


class TUCAM_INIT(Structure):
    _fields_ = [
        ("uiCamCount", c_uint32),
        ("pstrConfigPath", c_char_p),
    ]


class TUCAM_OPEN(Structure):
    _fields_ = [
        ("uiIdxOpen", c_uint32),
        ("hIdxTUCam", c_void_p),
    ]


class TUCAM_FRAME(Structure):
    _fields_ = [
        ("szSignature", c_char * 8),
        ("usHeader", c_ushort),
        ("usOffset", c_ushort),
        ("usWidth", c_ushort),
        ("usHeight", c_ushort),
        ("uiWidthStep", c_uint),
        ("ucDepth", c_ubyte),
        ("ucFormat", c_ubyte),
        ("ucChannels", c_ubyte),
        ("ucElemBytes", c_ubyte),
        ("ucFormatGet", c_ubyte),
        ("uiIndex", c_uint),
        ("uiImgSize", c_uint),
        ("uiRsdSize", c_uint),
        ("uiHstSize", c_uint),
        ("pBuffer", c_void_p),
    ]


class TUCAM_FILE_SAVE(Structure):
    _fields_ = [
        ("nSaveFmt", c_int32),
        ("pstrSavePath", c_char_p),
        ("pFrame", POINTER(TUCAM_FRAME)),
    ]


def TUCAM_Api_Init(init, timeout):
    log("init")
    init[0].uiCamCount = 0 if mode() == "no_camera" else 1
    return TUCAMRET.TUCAMRET_SUCCESS


def TUCAM_Api_Uninit():
    log("uninit")
    return TUCAMRET.TUCAMRET_SUCCESS


def TUCAM_Dev_Open(camera):
    log("open:" + str(camera[0].uiIdxOpen))
    if mode() == "open_failed":
        return TUCAMRET.TUCAMRET_FAILURE
    camera[0].hIdxTUCam = 0x1
    return TUCAMRET.TUCAMRET_SUCCESS


def TUCAM_Dev_Close(handle):
    log("close")
    return TUCAMRET.TUCAMRET_SUCCESS


def TUCAM_Capa_SetValue(handle, capa, value):
    return TUCAMRET.TUCAMRET_SUCCESS


def TUCAM_Prop_SetValue(handle, prop, value, flag):
    return TUCAMRET.TUCAMRET_SUCCESS


def TUCAM_Buf_Alloc(handle, frame):
    log("alloc")
    return TUCAMRET.TUCAMRET_SUCCESS


def TUCAM_Buf_Release(handle):
    log("release")
    return TUCAMRET.TUCAMRET_SUCCESS


def TUCAM_Buf_AbortWait(handle):
    log("abort")
    return TUCAMRET.TUCAMRET_SUCCESS


def TUCAM_Buf_WaitForFrame(handle, frame, timeout):
    global frames_waited
    frames_waited += 1
    log("frame")
    state = mode()
    if state == "read_exception":
        raise RuntimeError("driver read error")
    if state == "blocked":
        time.sleep(60)
    gate = os.environ.get("CAMERA_TEST_GATE")
    if gate:
        while not Path(gate).exists():
            time.sleep(0.01)
    if state == "read_failed":
        return TUCAMRET.TUCAMRET_FAILURE
    frame[0].usWidth = 640
    frame[0].usHeight = 480
    frame[0].uiImgSize = 24
    time.sleep(0.05)
    return TUCAMRET.TUCAMRET_SUCCESS


def TUCAM_Cap_Start(handle, capture_mode):
    log("start")
    return TUCAMRET.TUCAMRET_SUCCESS


def TUCAM_Cap_Stop(handle):
    log("stop")
    return TUCAMRET.TUCAMRET_SUCCESS


def TUCAM_File_SaveImage(handle, save):
    log("write")
    # The real SDK appends the extension selected by nSaveFmt.
    suffix = {TUIMG_FORMATS.TUFMT_JPG.value: ".jpg"}.get(save.nSaveFmt, "")
    target = Path(save.pstrSavePath.decode("utf-8") + suffix)
    state = mode()
    if state == "write_failed":
        target.write_bytes(b"partial")
        return TUCAMRET.TUCAMRET_FAILURE
    if state == "empty_file":
        target.touch()
        return TUCAMRET.TUCAMRET_SUCCESS
    if state == "bad_image":
        target.write_bytes(b"invalid JPEG")
        return TUCAMRET.TUCAMRET_SUCCESS
    target.write_bytes(bytes.fromhex("ffd8ff") + b"test image bytes")
    return TUCAMRET.TUCAMRET_SUCCESS