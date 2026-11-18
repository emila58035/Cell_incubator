"""Subprocess lifecycle checks with a fake TUCam SDK, without camera hardware."""

import asyncio
import importlib.util
import os
from pathlib import Path
import shutil
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

CAMERA_DIR = Path(__file__).resolve().parents[1]
FAKE_TUCAM_SOURCE = Path(__file__).resolve().parent / "fake_tucam.py"


def load_module(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def load_fake_tucam():
    """Import a private copy so each test starts from clean counters."""
    return load_module(FAKE_TUCAM_SOURCE, "tucam_sdk")


class CaptureTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        # The worker re-runs its own file, and a script's directory precedes
        # PYTHONPATH, so the copy must sit next to the fake SDK.
        shutil.copy(CAMERA_DIR / "usb_capture.py", self.root / "usb_capture.py")
        shutil.copy(FAKE_TUCAM_SOURCE, self.root / "tucam_sdk.py")
        self.worker = load_module(self.root / "usb_capture.py", "usb_capture")
        self.addCleanup(sys.modules.pop, "usb_capture", None)
        self.output = self.root / "photo.jpg"
        self.log = self.root / "events.txt"
        self.env = patch.dict(os.environ, {
            "INCUBATOR_CAMERA_BACKEND": "tucam",
            "CAMERA_TEST_LOG": str(self.log),
            "CAMERA_TEST_MODE": "success",
        })
        self.env.start()
        self.addCleanup(self.env.stop)

    def events(self):
        return self.log.read_text().splitlines()

    def test_defaults_to_platform_capture_backend(self):
        with patch.dict(os.environ, clear=True):
            with patch.object(sys, "platform", "linux"):
                self.assertEqual(self.worker.capture_backend(), "opencv")
            with patch.object(sys, "platform", "win32"):
                self.assertEqual(self.worker.capture_backend(), "tucam")

    def test_opencv_warms_up_and_releases_camera(self):
        frame = object()
        cv2 = Mock()
        camera = cv2.VideoCapture.return_value
        camera.isOpened.return_value = True
        camera.read.return_value = (True, frame)
        cv2.imwrite.return_value = True
        with patch.dict(os.environ, {"INCUBATOR_CAMERA_BACKEND": "opencv"}), \
                patch.dict(sys.modules, {"cv2": cv2}), \
                patch("usb_capture.time.monotonic", side_effect=[10, 10.5, 12]), \
                patch("usb_capture.time.time", return_value=1234):
            output = self.output.with_suffix(".jpeg")
            self.assertEqual(self.worker.capture_once(output, 2), 1234)
        cv2.VideoCapture.assert_called_once_with(2)
        self.assertEqual(camera.read.call_count, 2)
        cv2.imwrite.assert_called_once_with(str(output), frame)
        camera.release.assert_called_once_with()

    def test_success_records_frame_time_and_releases_camera(self):
        before = time.time()
        captured_at = asyncio.run(self.worker.capture_photo(self.output, device=2))
        self.assertLessEqual(before, captured_at)
        self.assertLessEqual(captured_at, time.time())
        self.assertTrue(self.output.read_bytes())
        events = self.events()
        self.assertEqual(events[:2], ["init", "open:2"])
        self.assertEqual(
            events[-6:], ["write", "abort", "stop", "release", "close", "uninit"],
        )
        self.assertEqual(events[2:4], ["alloc", "start"])
        self.assertGreater(len(events[4:-6]), 1)
        self.assertTrue(all(event == "frame" for event in events[4:-6]))
        self.assertGreaterEqual(captured_at - before, 2)

    def test_discards_warmup_frames_and_saves_settled_frame(self):
        fake = load_fake_tucam()
        with patch.dict(sys.modules, {"tucam_sdk": fake}), \
                patch("usb_capture.time.monotonic", side_effect=[10, 10.5, 11.5, 12]), \
                patch("usb_capture.time.time", return_value=1234):
            self.assertEqual(self.worker.capture_once(self.output), 1234)
        self.assertEqual(fake.frames_waited, 3)
        self.assertTrue(self.output.read_bytes())

    def test_device_and_encoding_failures_release_and_remove_partial_file(self):
        cases = {
            "no_camera": "no TUCam camera found",
            "open_failed": "cannot open TUCam camera",
            "read_failed": "cannot read TUCam camera frame",
            "read_exception": "driver read error",
            "write_failed": "cannot write JPEG image",
            "empty_file": "produced no image",
        }
        for mode, reason in cases.items():
            with self.subTest(mode=mode):
                self.log.write_text("")
                os.environ["CAMERA_TEST_MODE"] = mode
                with self.assertRaisesRegex(self.worker.CaptureError, reason):
                    asyncio.run(self.worker.capture_photo(self.output))
                self.assertFalse(self.output.exists())
                self.assertEqual(self.events()[-1], "uninit")

    async def wait_for_frame(self):
        deadline = time.monotonic() + 5
        while not self.log.exists() or "frame" not in self.log.read_text():
            if time.monotonic() >= deadline:
                self.fail("worker did not start reading")
            await asyncio.sleep(0.01)

    def test_timeout_stops_worker_and_keeps_event_loop_responsive(self):
        async def run():
            os.environ["CAMERA_TEST_MODE"] = "blocked"
            task = asyncio.create_task(self.worker.capture_photo(self.output, timeout=1.5))
            await self.wait_for_frame()
            # Stand in for client heartbeats while the driver's read is blocked.
            ticks = 0
            while not task.done():
                ticks += 1
                await asyncio.sleep(0.02)
            with self.assertRaisesRegex(self.worker.CaptureError, "timed out"):
                await task
            self.assertGreater(ticks, 5)
            self.assertFalse(self.output.exists())
            # A new capture can proceed after the old subprocess has been reaped.
            os.environ["CAMERA_TEST_MODE"] = "success"
            await self.worker.capture_photo(self.output)

        before = time.monotonic()
        asyncio.run(run())
        self.assertLess(time.monotonic() - before, 8)

    def test_cancellation_stops_worker_and_removes_partial_file(self):
        async def run():
            os.environ["CAMERA_TEST_MODE"] = "blocked"
            task = asyncio.create_task(self.worker.capture_photo(self.output))
            await self.wait_for_frame()
            self.output.write_bytes(b"partial")
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
            self.assertFalse(self.output.exists())

        asyncio.run(run())

    def test_existing_file_is_not_overwritten_or_deleted(self):
        self.output.write_bytes(b"existing")
        with self.assertRaisesRegex(ValueError, "already exists"):
            asyncio.run(self.worker.capture_photo(self.output))
        self.assertEqual(self.output.read_bytes(), b"existing")

    def test_requires_jpg_and_positive_timeout(self):
        with self.assertRaisesRegex(ValueError, r"\.jpg"):
            asyncio.run(self.worker.capture_photo(self.root / "photo.png"))
        # The SDK always appends .jpg, so a .jpeg target would be ambiguous.
        with self.assertRaisesRegex(ValueError, r"\.jpg"):
            asyncio.run(self.worker.capture_photo(self.root / "photo.jpeg"))
        with self.assertRaisesRegex(ValueError, "positive"):
            asyncio.run(self.worker.capture_photo(self.output, timeout=0))


if __name__ == "__main__":
    unittest.main(verbosity=2)
