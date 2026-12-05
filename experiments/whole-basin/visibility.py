"""Optional exact visibility shortcuts across complete large OSM water polygons."""
import argparse,functools,json,math,sqlite3
from pathlib import Path
from shapely import STRtree, from_wkb, covers, points, prepare, union_all
from shapely.geometry import LineString
from shapely.ops import transform
from audit_offline import PROJ,barrier_shape
from cases import parts
from audit_barrier_edges import connect

def build(source,out):
    if out.exists():raise FileExistsError(out)
    pending=out.with_suffix('.building')
    if pending.exists():raise FileExistsError(pending)
    n=0
    with connect(source) as src, sqlite3.connect(pending) as db:
        obs=[barrier_shape(transform(PROJ,from_wkb(blob))) for blob, in src.execute(
            "SELECT geom FROM barriers WHERE kind IN ('dam','weir','waterfall')")]
        obs=[(g.buffer(2) if g.geom_type=='Point' else g.buffer(1.5,cap_style='flat')
              if g.geom_type in ('LineString','MultiLineString') else g) for g in obs if not g.is_empty]
        ix=STRtree(obs)
        db.executescript('''CREATE TABLE wet(id INTEGER PRIMARY KEY, geom BLOB NOT NULL);
        CREATE VIRTUAL TABLE wet_bounds USING rtree(id,minx,maxx,miny,maxy);''')
        for geom, in src.execute("SELECT geom FROM water WHERE kind='reservoir' OR (kind IN ('lake','river','water') AND name<>'')"):
            raw=from_wkb(geom)
            # 5km² threshold in projected coordinates; coarse lower bound avoids
            # projecting every small water feature just to reject it.
            if raw.area<.0002:continue
            for poly in parts(transform(PROJ,raw),'Polygon'):
                if poly.area<5_000_000:continue
                strikes=ix.query(poly,predicate='intersects')
                wet=poly.difference(union_all([obs[i] for i in strikes])) if len(strikes) else poly
                if wet.is_empty:continue
                x,y,X,Y=wet.bounds;n+=1
                db.execute('INSERT INTO wet VALUES(?,?)',(n,wet.wkb))
                db.execute('INSERT INTO wet_bounds VALUES(?,?,?,?,?)',(n,x,X,y,Y))
    db.close()
    pending.replace(out)
    print('Indexed large water surfaces',n,flush=True)

class Visibility:
    def __init__(self,db):
        self.db=connect(Path(db))
    @functools.lru_cache(maxsize=64)
    def water(self,i):
        wet=from_wkb(self.db.execute('SELECT geom FROM wet WHERE id=?',(i,)).fetchone()[0])
        prepare(wet)
        return wet
    def shorten(self,track):
        if len(track)<6:return track
        dist=[0.]
        for a,b in zip(track,track[1:]):dist.append(dist[-1]+math.dist(a,b))
        if dist[-1]<1000:return track
        # Cheap spatial lookup in kilometre-sized bins along the track.
        ids=set();probes=[0]
        ix=0
        for i,d in enumerate(dist):
            if d-dist[ix]>=3500:
                probes.append(i);ix=i
        if probes[-1]!=len(track)-1:probes.append(len(track)-1)
        for i in probes:
            x,y=track[i]
            ids.update(r[0] for r in self.db.execute('''SELECT id FROM wet_bounds WHERE
                 minx<=? AND maxx>=? AND miny<=? AND maxy>=?''',(x,x,y,y)))
        if not ids:return track
        pts=points(track)
        shortcuts={}
        effort=0
        for i in sorted(ids):
            wet=self.water(i)
            marks=list(covers(wet,pts).nonzero()[0])
            # A sparse common scale keeps cost bounded even for very long routes.
            # Retain both ends of each wet section and at least one point per km.
            keep=[]
            prev=-2;last=-1
            for j in marks:
                j=int(j)
                if j!=prev+1:
                    if prev>=0:keep.append(prev)
                    keep.append(j);last=j
                elif dist[j]-dist[last]>=1000:
                    keep.append(j);last=j
                prev=j
            if prev>=0:keep.append(prev)
            keep=sorted(set(keep))
            for m,x in enumerate(keep[:-2]):
                if effort>=450:break
                # Candidate list balances a long shortcut with nearby checks.
                end=len(keep)-1
                indices=sorted({end,max(m+2,end-1),max(m+2,end-3),
                                m+2,min(end,m+4),min(end,m+8),min(end,m+16)},reverse=True)
                for k in indices:
                    y=keep[k]
                    direct=math.dist(track[x],track[y])
                    saved=dist[y]-dist[x]-direct
                    if saved<=max(25,shortcuts.get(x,(0,0))[1]):continue
                    effort+=1
                    if wet.covers(LineString([track[x],track[y]])):shortcuts[x]=(y,saved)
                    if effort>=450:break
            if effort>=450:break
        if not shortcuts:return track
        best=[0.]*len(track);nxt={}
        for i in range(len(track)-2,-1,-1):
            best[i]=best[i+1]
            if i in shortcuts:
                j,g=shortcuts[i]
                if g+best[j]>best[i]:best[i]=g+best[j];nxt[i]=j
        out=[track[0]];i=0
        while i+1<len(track):
            i=nxt.get(i,i+1);out.append(track[i])
        return out

if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('hydro',type=Path)
    p.add_argument('out',type=Path)
    x=p.parse_args();build(x.hydro,x.out)
