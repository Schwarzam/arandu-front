import unittest
from datetime import datetime, timedelta, timezone

from backend.app.status import build_status

NOW = datetime(2026, 12, 24, 12, 10, tzinfo=timezone.utc)
PROBE = {"catalogue": True, "images_checked": 40, "images_found": 40, "activity": {}}


def sample(minutes_ago, *, error=None, stream_error=None, length=0):
    stream = {"ok": stream_error is None, "length": length, "error": stream_error}
    return {"timestamp": (NOW - timedelta(minutes=minutes_ago)).isoformat(), "raw_stream": stream, "ingest_stream": stream, "delivery_stream": stream, "postgres": {"ok": error is None, "error": error}}


def status(samples, **probe):
    result = build_status(samples, {**PROBE, **probe}, [], NOW)
    return result, {service["key"]: service for service in result["services"]}


class StatusTests(unittest.TestCase):
    def test_lost_monitor_connection_is_not_an_outage(self):
        result, services = status([sample(1, error="connection already closed")])
        self.assertEqual(result["overall"], "operational")
        self.assertEqual(services["catalogue"]["slots"][-1], "unknown")
        self.assertIsNone(services["catalogue"]["uptime"])

    def test_real_database_error_is_shown(self):
        _, services = status([sample(1), sample(2, error="could not connect")])
        self.assertEqual((services["catalogue"]["slots"][-1], services["catalogue"]["uptime"]), ("partial", 0.5))

    def test_missing_stream_is_an_empty_queue(self):
        _, services = status([sample(1, stream_error="no such key")])
        self.assertEqual(services["intake"]["state"], "operational")

    def test_unreachable_queue_and_missing_images(self):
        result, services = status([sample(1, stream_error="Timeout")], images_found=10)
        self.assertEqual((services["intake"]["state"], services["images"]["state"], result["overall"]), ("down", "degraded", "degraded"))

    def test_catalogue_down(self):
        result, _ = status([sample(1)], catalogue=False, images_checked=0)
        self.assertEqual(result["overall"], "down")

    def test_stale_or_missing_monitor_is_unknown(self):
        for samples in ([], [sample(60)]):
            result, services = status(samples)
            self.assertEqual((services["intake"]["state"], result["overall"]), ("unknown", "unknown"))

    def test_slots_cover_a_day_and_keep_peaks(self):
        result, services = status([sample(1, length=5), sample(3, length=9), sample(60 * 30)])
        self.assertEqual(len(services["intake"]["slots"]), 48)
        self.assertEqual(result["queues"]["intake"][-1], 9)
        self.assertEqual(services["intake"]["slots"].count("up"), 1)


if __name__ == "__main__":
    unittest.main()
