import asyncio
import unittest

from backend.app import names


class NameTests(unittest.TestCase):
    def test_clean_name(self):
        self.assertEqual(names.clean_name("  SN   2018cow "), "SN 2018cow")
        for value in ("123 456", "a;b", 'x"y', "a\\b", "é1", "x" * 81):
            self.assertIsNone(names.clean_name(value))

    def test_quotes_are_escaped(self):
        self.assertIn("Barnard''s star", names.alert_name_condition("Barnard's star"))

    def test_sesame(self):
        xml = """<Sesame><Target><Resolver name="N=NED"><jradeg>150.2</jradeg><jdedeg>+2.7</jdedeg><oname>A  1</oname></Resolver>
        <Resolver name="Vl=VizieR (local)"><jradeg>150.2</jradeg><jdedeg>+2.7</jdedeg><oname>{A} 1</oname></Resolver></Target></Sesame>"""
        found = names.parse_sesame(xml)
        self.assertEqual([(item["source"], item["name"], item["dec"]) for item in found], [("NED", "A 1", 2.7)])
        self.assertEqual(names.parse_sesame("<Sesame><Target><INFO>Nothing found</INFO></Target></Sesame>"), [])

    def test_fink_merges_aliases(self):
        row = {"d:fullname": "SN 2018cow", "d:ra": "244.0", "d:declination": "22.2", "d:redshift": "nan", "d:type": "nan"}
        found = names.parse_fink([row, row])
        self.assertEqual(len(found), 1)
        self.assertIsNone(found[0]["redshift"])
        self.assertTrue(found[0]["url"].endswith("/object/2018cow"))

    def test_failed_service_is_reported_and_not_cached(self):
        async def good():
            return [names.target("NED", "A")]

        async def bad():
            raise RuntimeError

        answer = asyncio.run(names.collect("test", "a", {"NED": good(), "ZTF": bad()}))
        self.assertEqual((len(answer["targets"]), answer["unavailable"]), (1, ["ZTF"]))
        self.assertIsNone(names.cached("test", "a"))

    def test_nearest_by_name(self):
        found = names.nearest_by_name([names.target("NED", "A", separation=3), names.target("NED", "B", separation=2), names.target("NED", "A", separation=1)])
        self.assertEqual([(item["name"], item["separation_arcsec"]) for item in found], [("A", 1), ("B", 2)])


if __name__ == "__main__":
    unittest.main()
