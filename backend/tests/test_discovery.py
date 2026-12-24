import unittest
from datetime import datetime, timezone

from backend.app.discovery import QueryError, parse_discovery, time_range

NOW = datetime(2026, 12, 24, 15, tzinfo=timezone.utc)


def sql(query):
    return parse_discovery(query, 100, NOW).sql()


class DiscoveryTests(unittest.TestCase):
    def test_dates_are_inclusive_utc_days(self):
        for query in ("date:2026-12-08", "date:61382", "date:2026-12-08..2026-12-08"):
            self.assertIn("s.midpoint_mjd >= 61382.00000000 AND s.midpoint_mjd < 61383.00000000", sql(query))
        self.assertIn("s.midpoint_mjd >= 61382.10000000 AND s.midpoint_mjd < 61382.20000000", sql("date:61382.1..61382.2"))

    def test_open_and_relative_ranges(self):
        self.assertEqual(time_range("2026-12-08..", NOW)[1], None)
        self.assertEqual(time_range("..2026-12-08", NOW), (None, datetime(2026, 12, 9, tzinfo=timezone.utc)))
        self.assertEqual(time_range("7d", NOW), (datetime(2026, 12, 17, 15, tzinfo=timezone.utc), None))
        self.assertEqual(time_range("yesterday", NOW), (datetime(2026, 12, 23, tzinfo=timezone.utc), datetime(2026, 12, 24, tzinfo=timezone.utc)))

    def test_filters_combine_with_a_position(self):
        query = sql("150.4 2 30 date:2026-12-08 band:f158,F062 snr:10 exclude:solar-system points:2 first:61380..")
        for part in ("q3c_radial_query", "ORDER BY separation_deg", "IN ('F158', 'F062')", "ABS(s.snr) >= 10", "a.ss_matches = '[]'", "> 2", "o.first_dia_source_mjd >= 61380"):
            self.assertIn(part, query)
        self.assertEqual(query.count("JOIN"), 2)

    def test_published_uses_timestamps(self):
        self.assertIn("a.ingested_at < '2026-12-16T00:00:00'", sql("published:2026-12-15"))

    def test_last_limits_results(self):
        self.assertTrue(parse_discovery("last:25", 100).newest_only)
        self.assertIn("TOP 100 ", sql("last:900 band:F158"))
        self.assertIn("TOP 5 ", sql("last:5 band:F158"))

    def test_invalid_queries(self):
        for query in ("", "hello", "foo:1", "band:F999", "date:2026-13-40", "date:2026-12-08..2026-12-01", "date:..", "date:61382.5", "snr:-1", "reliability:2", "id:0", "id:5 band:F158", "400 0 1", "1 1 9000", "match:ned", "match:nothing date:7d", "classification:x'--", "band:F158 band:F062", "last:0", "points:1;2", "published:9999-12-31"):
            with self.subTest(query), self.assertRaises(QueryError):
                sql(query)


if __name__ == "__main__":
    unittest.main()
