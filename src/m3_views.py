"""Trusted projection; raw model hashes never leave this adapter."""
import json


class Views:
    def __init__(self,executor):
        self.e=executor; self.db=executor.db
        self.db.execute('CREATE TABLE IF NOT EXISTS m3_aliases(kind TEXT,raw TEXT,alias TEXT,PRIMARY KEY(kind,raw),UNIQUE(kind,alias))')
        self.db.commit()

    def alias(self,kind,raw):
        if kind not in ('point','snapshot','model'): raise ValueError('alias_kind')
        with self.db:
            row=self.db.execute('SELECT alias FROM m3_aliases WHERE kind=? AND raw=?',(kind,raw)).fetchone()
            if row: return row[0]
            n=self.db.execute('SELECT count(*) FROM m3_aliases WHERE kind=?',(kind,)).fetchone()[0]+1
            alias=f'{kind}_{n:06d}'
            self.db.execute('INSERT INTO m3_aliases VALUES (?,?,?)',(kind,raw,alias))
        return alias

    def resolve(self,kind,alias):
        row=self.db.execute('SELECT raw FROM m3_aliases WHERE kind=? AND alias=?',(kind,alias)).fetchone()
        if not row: raise ValueError('unknown_handle')
        return row[0]

    def project(self,aware=False):
        if type(aware)!=bool: raise ValueError('access_mode')
        spec=self.e.spec
        public=dict(dimension=spec.dimension,bounds=[[0.,1.]]*spec.dimension,
                    objectives=spec.objectives,directions=['min']*spec.objectives,
                    constraints_per_group=spec.constraints_per_group,cost_ratio=spec.cost_ratio,
                    feasibility='g<=0',api_version='m3-v1')
        points={}
        view = self.e.view(aware)
        # One alias lookup per history, one atomic insertion per new batch.
        # Preserve first-observation order, including partially bought points.
        handles = dict(self.db.execute("SELECT raw,alias FROM m3_aliases WHERE kind='point'"))
        fresh = []
        for row in view['observations']:
            x=json.dumps(row['point'],separators=(',',':'))
            if x not in handles:
                handles[x] = f'point_{len(handles)+1:06d}'
                fresh.append((x,handles[x]))
            if x not in points:
                points[x]=dict(point_id=handles[x],x=row['point'],
                               mask={g:False for g in 'FME'},values={})
            p=points[x]
            p['mask'][row['group']]=True; p['values'][row['group']]=row['value']
        if fresh:
            with self.db:
                self.db.executemany("INSERT INTO m3_aliases VALUES ('point',?,?)",fresh)
        budget=view.get('budget') if aware else None
        return dict(spec_view=public,observations=list(points.values()),budget_view=budget)
