"""Legacy FULL schedule migration and lighting preference compatibility."""

import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from camera_api import CameraAPI, ScheduleUpdate


class LightingSettingsTest(unittest.IsolatedAsyncioTestCase):
    async def test_legacy_schedule_migration_and_updates(self):
        schema = (Path(__file__).resolve().parents[1] / "schema.sql").read_text(encoding="utf-8")
        schema = schema.replace("  full_light INTEGER NOT NULL DEFAULT 0,\n  light_pattern TEXT,\n",
                                "  full_light INTEGER NOT NULL DEFAULT 0,\n")
        for full_light in (False, True):
            with self.subTest(full_light=full_light), tempfile.TemporaryDirectory(
                    dir=Path(__file__).resolve().parents[2] / "tmp") as directory:
                database = Path(directory) / "test.db"

                def connect():
                    conn = sqlite3.connect(database)
                    conn.row_factory = sqlite3.Row
                    return conn

                with closing(connect()) as conn, conn:
                    conn.executescript(schema)
                    conn.execute("UPDATE camera_schedule SET full_light = ?", (int(full_light),))

                def create_api():
                    return CameraAPI(connect, lambda: "test", lambda ws: "test",
                                     Path(directory) / "photos", None, lambda: {})

                api = create_api()
                await api.start()
                try:
                    self.assertEqual((await api.schedule())["light_pattern"], "FULL" if full_light else None)
                    # A subsequent startup must preserve an explicitly cleared setting.
                    await api.update_schedule(ScheduleUpdate(enabled=False, light_pattern=None, full_light=True))
                finally:
                    await api.stop()
                api = create_api()
                await api.start()
                try:
                    self.assertIsNone((await api.schedule())["light_pattern"])
                    for pattern in ("LEFT", "WHITE_RIGHT"):
                        saved = await api.update_schedule(ScheduleUpdate(enabled=False, light_pattern=pattern, full_light=True))
                        self.assertEqual(saved["light_pattern"], pattern)
                        self.assertFalse(saved["full_light"])
                        unchanged = await api.update_schedule(ScheduleUpdate(enabled=False))
                        self.assertEqual(unchanged["light_pattern"], pattern)
                    legacy = await api.update_schedule(ScheduleUpdate(enabled=False, full_light=True))
                    self.assertEqual(legacy["light_pattern"], "FULL")
                    self.assertTrue(legacy["full_light"])
                    legacy = await api.update_schedule(ScheduleUpdate(enabled=False, full_light=False))
                    self.assertIsNone(legacy["light_pattern"])
                    with closing(connect()) as conn:
                        row = conn.execute("SELECT full_light, light_pattern FROM camera_schedule").fetchone()
                        self.assertEqual(tuple(row), (0, None))
                finally:
                    await api.stop()


if __name__ == "__main__":
    unittest.main()
