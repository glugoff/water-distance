"""Independently intersect published graph edges with pinned OSM obstruction geometry."""
import argparse,collections,json,sqlite3
from pathlib import Path
from shapely import from_wkb
from shapely.ops import transform
from audit_offline import PROJ,barrier_shape

def connect(p):
    return sqlite3.connect(p.resolve().as_uri()+'?mode=ro',uri=True)

def audit(hydro, atlas):
    flags=[]
    stats=collections.Counter()
    with connect(hydro) as s, connect(atlas) as a:
        for oid,kind,tags,blob in s.execute("select id,kind,tags,geom from barriers where kind in ('dam','weir','waterfall')"):
            barrier=barrier_shape(transform(PROJ,from_wkb(blob)))
            if barrier.is_empty: continue
            stats['mapped_obstructions']+=1
            x,y,X,Y=barrier.bounds
            for eid,ek,source,geom in a.execute("""select e.id,e.kind,e.source,e.geom from edge_bounds r
                       join edges e on r.id=e.id where r.minx<=? and r.maxx>=? and r.miny<=? and r.maxy>=?""",(X,x,Y,y)):
                g=from_wkb(geom)
                if not g.intersects(barrier): continue
                inter=g.intersection(barrier)
                relation=('interior_overlap' if inter.length>0.05 else
                          'proper_crossing' if g.crosses(barrier) or (barrier.geom_type=='Point' and g.contains(barrier)) else
                          'boundary_touch')
                stats[relation]+=1
                if relation=='boundary_touch':continue
                wt=s.execute("select tags from ways where id=?",(source,)).fetchone() if ek in ('river','stream','canal') else None
                tags=json.loads(tags)
                lock=bool(wt and json.loads(wt[0]).get('lock')=='yes')
                flags.append(dict(barrier=oid,kind=kind,tags=tags,relation=relation,edge=eid,
                                  edge_kind=ek,source=source,mapped_lock=lock,overlap_m=round(inter.length,2)))
    return dict(stats),flags

if __name__=='__main__':
    p=argparse.ArgumentParser()
    for field in ('hydrology','atlas','out'):p.add_argument(field,type=Path)
    a=p.parse_args()
    stats,flags=audit(a.hydrology,a.atlas)
    a.out.write_text(json.dumps(dict(summary=stats,flags=flags),ensure_ascii=False,indent=2),encoding='utf-8')
    print(stats,collections.Counter((f['relation'],f['mapped_lock']) for f in flags))
