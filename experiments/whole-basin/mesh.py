"""Water-only reservoir graph. Inputs are projected metric coordinates."""
from collections import defaultdict
from dataclasses import dataclass
import heapq,math
from shapely import STRtree,constrained_delaunay_triangles,make_valid,prepare,union_all
from shapely.geometry import Point,LineString,Polygon

def polygons(g):
 if g.geom_type=='Polygon':
  if not g.is_empty:yield g
 elif hasattr(g,'geoms'):
  for item in g.geoms:yield from polygons(item)
def XY(p):
 return (float(p[0]),float(p[1]))
def centroid(t):
 v=t.centroid;return (v.x,v.y)
def midway(a,b):
 return ((a[0]+b[0])/2,(a[1]+b[1])/2)
def ekey(a,b):return tuple(sorted((a,b)))
def distance(a,b):return math.hypot(a[0]-b[0],a[1]-b[1])

@dataclass(frozen=True)
class Path:
 points: list
 distance: float

class Reservoir:
 def __init__(self,water,barriers=()):
  # A mapped linear dam cuts the wet surface even if the water polygon
  # rendering overlaps it. An area dam already has its own footprint.
  obs=[g.buffer(1.5,cap_style='flat') if g.geom_type in ('LineString','MultiLineString') else g
       for g in barriers if not g.is_empty]
  allowed=make_valid(water.difference(union_all(obs))) if obs else make_valid(water)
  self.parts=list(polygons(allowed))
  self.area=union_all(self.parts)
  prepare(self.area)
  self.tris=[];self.centers=[];self.adj=[];self.groups=[]
  for group,part in enumerate(self.parts):
   portals=defaultdict(list)
   triangles=constrained_delaunay_triangles(part)
   for t in polygons(triangles):
    i=len(self.tris)
    self.tris.append(t); self.centers.append(centroid(t));self.adj.append([]);self.groups.append(group)
    a,b,c,_=map(XY,t.exterior.coords)
    for e in (ekey(a,b),ekey(b,c),ekey(c,a)):portals[e].append(i)
   for (a,b),links in portals.items():
    if len(links)!=2:continue # no corner or seam jump
    u,v=links;c=midway(a,b)
    w=distance(self.centers[u],c)+distance(c,self.centers[v])
    self.adj[u].append((v,c,w));self.adj[v].append((u,c,w))
  self.index=STRtree(self.tris)
 def anchors(self,pt):
  return list(map(int,self.index.query(Point(pt),predicate='covered_by')))
 def visible(self,a,b):
  if a==b:return True
  l=LineString([a,b]);return any(p.covers(l) for p in self.parts)
 def route(self,a,b):
  a,b=XY(a),XY(b)
  starts=self.anchors(a);ends=set(self.anchors(b))
  if not starts or not ends:return None
  if self.visible(a,b):return Path([a,b],distance(a,b))
  go={self.groups[i] for i in ends}
  starts=[s for s in starts if self.groups[s] in go]
  if not starts:return None
  seq=[];cost={};prev={}
  for i in starts:
   c=distance(a,self.centers[i]);cost[i]=c;heapq.heappush(seq,(c+distance(self.centers[i],b),i))
  stop,best=None,math.inf
  while seq:
   f,i=heapq.heappop(seq)
   if f>=best:break
   q=cost[i];h=distance(self.centers[i],b)
   if f>q+h+1e-7:continue
   if i in ends and q+h<best:stop,best=i,q+h
   for j,p,w in self.adj[i]:
    z=q+w
    if z<cost.get(j,math.inf):
     cost[j]=z;prev[j]=(i,p)
     heapq.heappush(seq,(z+distance(self.centers[j],b),j))
  if stop is None:return None
  path=[b,self.centers[stop]]
  while stop in prev:
   stop,via=prev[stop]
   path.extend([via,self.centers[stop]])
  path.append(a);path.reverse()
  out=[a];i=0
  while i<len(path)-1:
   j=min(i+40,len(path)-1)
   while j>i+1 and not self.visible(path[i],path[j]):j-=1
   if path[j]!=out[-1]:out.append(path[j])
   i=j
  return Path(out,sum(distance(a,b) for a,b in zip(out,out[1:])))