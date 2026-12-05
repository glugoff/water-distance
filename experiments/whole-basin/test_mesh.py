import unittest
from shapely.geometry import LineString,Polygon,box
from mesh import Reservoir
class ReservoirTest(unittest.TestCase):
 def test_open_water(self):
  g=Reservoir(box(0,0,140,90));r=g.route((10,40),(130,40))
  self.assertAlmostEqual(r.distance,120)
 def test_island(self):
  body=box(0,0,140,90).difference(box(45,12,92,65))
  g=Reservoir(body);r=g.route((10,40),(130,40))
  self.assertIsNotNone(r);self.assertGreater(r.distance,120)
  self.assertTrue(body.covers(LineString(r.points)))
 def test_dam(self):
  g=Reservoir(box(0,0,140,90),[LineString([(70,-10),(70,100)])])
  self.assertIsNone(g.route((10,40),(130,40)))
 def test_two_dry_corners(self):
  from shapely import union_all
  g=Reservoir(union_all([box(0,0,100,100),box(100,100,150,150)]))
  self.assertIsNone(g.route((80,80),(120,120)))
 def test_dry_marker(self):
  g=Reservoir(box(0,0,140,90));self.assertIsNone(g.route((10,40),(185,40)))
if __name__=='__main__':unittest.main()