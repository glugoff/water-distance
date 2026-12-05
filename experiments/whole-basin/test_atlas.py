"""End-to-end atlas checks on a sourced topology, with and without a mapped dam."""
import argparse
import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from atlas_compile import construct
from atlas_route import Atlas, P, latlon
from extract import main as extract

HERE = Path(__file__).resolve().parent
WEST = (55.006, 48.991)
EAST = (55.014, 49.024)

class AtlasChecks(unittest.TestCase):
    def build(self, add_dam=False, ignore_obstructions=False):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        scope = root / "scope.json"
        scope.write_text(json.dumps({"geometry":{"type":"Polygon","coordinates":[
            [[48,54],[50,54],[50,56],[48,56],[48,54]]
        ]}}),encoding="utf-8")
        pbf = HERE / "fixtures" / "reservoir.osm"
        if add_dam:
            pbf = root / "blocked.osm"
            src = (HERE / "fixtures" / "reservoir.osm").read_text(encoding="utf-8")
            src = src.replace(' <way id="50">', ''' <node id="12" lat="54.999" lon="49.010"/>
 <node id="13" lat="55.021" lon="49.010"/>
 <way id="50">''').replace("</osm>",''' <way id="55"><nd ref="12"/><nd ref="13"/><tag k="waterway" v="dam"/></way>
</osm>''')
            pbf.write_text(src,encoding="utf-8")
        raw, atlas = root / "hydro.sqlite", root / "atlas.sqlite"
        with contextlib.redirect_stdout(io.StringIO()):
            extract(argparse.Namespace(pbf=pbf, scope=scope, out=raw, index="sparse_mem_array"))
            construct(raw, atlas, ignore_obstructions)
        graph=Atlas(atlas)
        self.addCleanup(graph.db.close)
        return graph

    def test_tributaries_join_in_water(self):
        graph = self.build()
        r = graph.route(WEST,EAST)
        self.assertNotIn("error",r)
        self.assertGreater(r["DistanceM"], 2000)
        self.assertAlmostEqual(r["Route"][0][1], WEST[1], places=6)
        self.assertAlmostEqual(r["Route"][-1][1], EAST[1], places=6)
        self.assertEqual(r["DistanceM"], graph.route(EAST,WEST)["DistanceM"])

    def test_full_width_dam_disconnects_tributaries(self):
        graph = self.build(add_dam=True)
        self.assertGreater(graph.db.execute("SELECT count(DISTINCT component) FROM components").fetchone()[0],1)
        self.assertEqual(graph.route(WEST,EAST).get("error"),"no_connected_path")
        self.assertEqual(graph.route(EAST,WEST).get("error"),"no_connected_path")
        self.assertNotIn("error",graph.route(WEST,(55.005,49.007)))

    def test_distance_mode_keeps_mapped_water_through_dam(self):
        blocked = self.build(add_dam=True)
        self.assertEqual(blocked.route(WEST,EAST).get("error"),"no_connected_path")
        measuring = self.build(add_dam=True, ignore_obstructions=True)
        there, back = measuring.route(WEST,EAST), measuring.route(EAST,WEST)
        self.assertGreater(there["DistanceM"], 2000)
        self.assertEqual(there["DistanceM"], back["DistanceM"])
        self.assertEqual(measuring.route(WEST, (55.05,49.05)).get("error"),"point_not_in_water")
        self.assertEqual(measuring.db.execute("SELECT v FROM meta WHERE k='ignore_obstructions'").fetchone(),("true",))

    def test_land_pin_snaps_to_nearest_shore(self):
        graph = self.build()
        hits,gap = graph.anchor(P((54.9991,49.014)),300)
        self.assertAlmostEqual(gap,100,delta=5)
        self.assertAlmostEqual(latlon(hits[0].chain[0])[0],55,places=5)
        self.assertEqual(graph.anchor(P((54.9965,49.014)),300),([], -1))

if __name__ == "__main__":
    unittest.main()
