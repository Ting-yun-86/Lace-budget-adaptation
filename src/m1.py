"""Trusted, single-owner evaluation service. Strategy isolation belongs to M3."""
from dataclasses import dataclass
import hashlib
import json
import math
import os
from pathlib import Path
import sqlite3
import time

def encode(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False)

def fingerprint(value):
    return hashlib.sha256(encode(value).encode()).hexdigest()

class Unresolved(RuntimeError): pass
class Busy(RuntimeError): pass

@dataclass(frozen=True)
class ProblemSpec:
    name: str
    implementation: str
    dimension: int = 10
    objectives: int = 2
    constraints_per_group: int = 1
    cost_ratio: int = 5

    def normalize(self, points):
        result=[]
        for point in points:
            if len(point)!=self.dimension: raise ValueError('dimension')
            x=tuple(float(v) for v in point)
            if any(not math.isfinite(v) or not 0<=v<=1 for v in x): raise ValueError('coordinate')
            result.append(tuple(0.0 if v==0 else v for v in x))
        return result

class Benchmark:
    """Scalar transcription of formulas; sources/attribution in docs/m1_sources.md."""
    def __init__(self, name, dimension=10):
        if name not in ('MW7','LIRCMOP1') or dimension!=10: raise ValueError('unsupported specification')
        self.spec=ProblemSpec(name, hashlib.sha256(Path(__file__).read_bytes()).hexdigest(), dimension)

    def evaluate(self, group, x):
        if group not in ('F','M','E'): raise ValueError('group')
        if self.spec.name=='MW7':
            g=1+sum(2*(x[i]+(x[i-1]-.5)**2-1)**2 for i in range(1,len(x)))
            f1=g*x[0]; f2=g*math.sqrt(max(0.0,1-x[0]**2))
            if group=='F': return [f1,f2]
            angle=math.atan2(f2,f1); radius=f1*f1+f2*f2
            return [radius-(1.2+.4*math.sin(4*angle)**16)**2] if group=='M' else [(1.15-.2*math.sin(4*angle)**8)**2-radius]
        if group in ('F','M'):
            odd=sum((v-math.sin(.5*math.pi*x[0]))**2 for v in x[2::2])
        if group in ('F','E'):
            even=sum((v-math.cos(.5*math.pi*x[0]))**2 for v in x[1::2])
        if group=='F': return [x[0]+odd, 1-x[0]**2+even]
        v=odd if group=='M' else even
        return [(.5-v)*(.51-v)]

class Executor:
    def __init__(self, directory, backend, budgets, *, cache=None, require_initialization=True, unknown_replay_limit=0, logical_run_id=None):
        if set(budgets)!=set('FME') or any(type(v)!=int or v<0 for v in budgets.values()): raise ValueError('budgets')
        if unknown_replay_limit not in (0,1): raise ValueError('engineering replay limit')
        self.replay_limit=unknown_replay_limit
        self.backend=backend; self.spec=backend.spec; self.budgets=dict(budgets)
        self.cache=cache; self.directory=Path(directory); self.directory.mkdir(parents=True,exist_ok=True)
        self.prediction_service=None
        self.lock=(self.directory/'owner.lock').open('a+b'); self.lock.seek(0)
        if os.name=='nt':
            import msvcrt
            try:
                if os.fstat(self.lock.fileno()).st_size==0: self.lock.write(b'0'); self.lock.flush()
                self.lock.seek(0)
                msvcrt.locking(self.lock.fileno(),msvcrt.LK_NBLCK,1)
            except OSError: self.lock.close(); raise Busy('active owner')
        else:
            import fcntl
            try: fcntl.flock(self.lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except OSError: self.lock.close(); raise Busy('active owner')
        logical_run_id=logical_run_id or self.directory.name
        catalog=sqlite3.connect(self.directory.parent/'run_catalog.sqlite')
        try:
            catalog.execute('CREATE TABLE IF NOT EXISTS runs(id TEXT PRIMARY KEY,path TEXT UNIQUE NOT NULL)')
            with catalog:
                old=catalog.execute('SELECT path FROM runs WHERE id=?',(logical_run_id,)).fetchone()
                if old and old[0]!=str(self.directory.resolve()):
                    self.lock.close(); self.lock=None
                    raise ValueError('logical run already bound to another directory')
                catalog.execute('INSERT OR IGNORE INTO runs VALUES (?,?)',(logical_run_id,str(self.directory.resolve())))
        finally: catalog.close()
        self.db=sqlite3.connect(self.directory/'ledger.sqlite')
        self.db.execute('PRAGMA journal_mode=WAL'); self.db.execute('PRAGMA synchronous=FULL'); self.db.execute('PRAGMA foreign_keys=ON')
        self.db.executescript('''
        CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY,v TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS commands(id TEXT PRIMARY KEY,payload TEXT NOT NULL,prefix TEXT NOT NULL,cut INTEGER NOT NULL,state TEXT NOT NULL,response TEXT);
        CREATE TABLE IF NOT EXISTS purchases(k TEXT PRIMARY KEY,g TEXT NOT NULL,x TEXT NOT NULL,request TEXT NOT NULL REFERENCES commands(id),state TEXT NOT NULL,value TEXT);
        CREATE TABLE IF NOT EXISTS attempts(id INTEGER PRIMARY KEY,k TEXT NOT NULL REFERENCES purchases(k),request TEXT NOT NULL REFERENCES commands(id),state TEXT NOT NULL,source TEXT NOT NULL,value TEXT);
        CREATE TABLE IF NOT EXISTS observations(k TEXT PRIMARY KEY REFERENCES purchases(k),g TEXT NOT NULL,x TEXT NOT NULL,value TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY,kind TEXT NOT NULL,body TEXT NOT NULL);
        ''')
        identity=encode(dict(spec=self.spec.__dict__,budgets=budgets,require_initialization=require_initialization,unknown_replay_limit=unknown_replay_limit,cache_enabled=cache is not None,logical_run_id=logical_run_id))
        existing=self.get('identity')
        if existing and existing!=identity: self.close(); raise ValueError('run identity changed')
        if not existing:
            with self.db:
                self.set('identity',identity); self.set('status','running')
                self.set('initialized','0' if require_initialization else '1')

    def close(self):
        if getattr(self,'db',None): self.db.close(); self.db=None
        if getattr(self,'lock',None): self.lock.close(); self.lock=None

    def get(self,k):
        row=self.db.execute('SELECT v FROM meta WHERE k=?',(k,)).fetchone()
        return row[0] if row else None

    def set(self,k,v): self.db.execute('INSERT OR REPLACE INTO meta VALUES (?,?)',(k,v))
    def key(self,g,x): return fingerprint([self.spec.__dict__,g,x])
    def event(self,kind,body): self.db.execute('INSERT INTO events(kind,body) VALUES (?,?)',(kind,encode(body)))

    def accounting(self):
        counts={g:{'settled':0,'reserved':0} for g in 'FME'}
        for g,state,n in self.db.execute('SELECT g,state,count(*) FROM purchases GROUP BY g,state'):
            counts[g]['settled' if state=='ready' else 'reserved']+=n
        attempts=[dict(zip(('id','key','request','state','source'),r)) for r in self.db.execute('SELECT id,k,request,state,source FROM attempts')]
        physical={g:{'known_backend':0,'unknown_backend':0,'cache_receipts':0} for g in 'FME'}
        for g,state,source in self.db.execute('SELECT p.g,a.state,a.source FROM attempts a JOIN purchases p ON p.k=a.k'):
            if source=='backend': physical[g]['known_backend' if state in ('receipt_saved','invalid_receipt') else 'unknown_backend']+=1
            elif state=='receipt_saved': physical[g]['cache_receipts']+=1
        return dict(logical=counts,attempts=attempts,physical=physical,ticks=counts['M']['settled']+self.spec.cost_ratio*counts['E']['settled'])

    def view(self,aware=False):
        if self.get('initialized')!='1': return {'observations':[]}
        rows=[dict(group=g,point=json.loads(x),value=json.loads(v)) for g,x,v in self.db.execute('SELECT g,x,value FROM observations ORDER BY rowid')]
        out={'observations':rows}
        if aware:
            a=self.accounting()['logical']
            out['budget']={g:dict(total=self.budgets[g],**a[g],remaining=self.budgets[g]-sum(a[g].values())) for g in 'FME'}
        return out

    def archive(self):
        points={}
        for g,x,v in self.db.execute('SELECT g,x,value FROM observations'):
            points.setdefault(x,{})[g]=json.loads(v)
        feasible=[dict(point=json.loads(x),F=v['F']) for x,v in points.items() if set(v)==set('FME') and all(t<=0 for g in 'ME' for t in v[g])]
        return [p for p in feasible if not any(all(a<=b for a,b in zip(q['F'],p['F'])) and any(a<b for a,b in zip(q['F'],p['F'])) for q in feasible)]

    def execute(self,request,group,points,*,hook=lambda stage:None,_initial=False):
        try:
            if group not in ('F','M','E'): raise ValueError('group')
            points=self.spec.normalize(points)
            if not isinstance(request,str) or not request or not points: raise ValueError('request')
        except (ValueError,TypeError,OverflowError):
            with self.db: self.event('rejected',dict(reason='invalid command; zero dispatch'))
            raise
        payload=encode([group,points])
        old=self.db.execute('SELECT payload,state,response FROM commands WHERE id=?',(request,)).fetchone()
        if old:
            if old[0]!=payload: raise ValueError('request ID content mismatch')
            if old[1]=='committed': return json.loads(old[2])
            return self.resume(request,hook=hook)
        if self.get('status')!='running': raise Unresolved(self.get('status'))
        if self.get('initialized')!='1' and not _initial: raise ValueError('initialization required')
        if self.db.execute("SELECT 1 FROM commands WHERE state!='committed'").fetchone(): raise Unresolved('pending command')
        if self.get('m2_required') and self.prediction_service is None:
            raise Unresolved('M2 service must be attached before new purchases')
        known={r[0] for r in self.db.execute('SELECT k FROM purchases')}
        available=self.budgets[group]-sum(self.accounting()['logical'][group].values())
        prefix=[]; new=[]
        for x in points:
            k=self.key(group,x)
            if k not in known:
                if not available: break
                new.append((k,group,encode(x),request,'reserved',None)); known.add(k); available-=1
            prefix.append(x)
        with self.db:
            if self.prediction_service is not None:
                self.prediction_service.freeze(request,group,points,new,initial=_initial)
            self.db.execute('INSERT INTO commands VALUES (?,?,?,?,?,NULL)',(request,payload,encode(prefix),len(prefix)<len(points),'prepared'))
            self.db.executemany('INSERT INTO purchases VALUES (?,?,?,?,?,?)',new)
            self.event('prepared',dict(request=request,requested=len(points),prefix=len(prefix),new=len(new)))
        hook('prepared')
        return self.resume(request,hook=hook)

    def resume(self,request,*,hook=lambda stage:None):
        if self.get('status')=='implementation_error': raise Unresolved('adapter version requires repair')
        row=self.db.execute('SELECT payload,prefix,cut,state,response FROM commands WHERE id=?',(request,)).fetchone()
        if not row: raise ValueError('unknown request')
        if row[3]=='committed': return json.loads(row[4])
        if self.db.execute("SELECT 1 FROM attempts WHERE request=? AND state='dispatched'",(request,)).fetchone():
            with self.db: self.set('status','unresolved')
            raise Unresolved('dispatched attempt has no durable receipt; no automatic replay')
        group=json.loads(row[0])[0]
        for k,x in self.db.execute("SELECT k,x FROM purchases WHERE request=? AND state='reserved' ORDER BY rowid",(request,)).fetchall():
            cached=self.cache is not None and k in self.cache
            with self.db:
                cursor=self.db.execute('INSERT INTO attempts(k,request,state,source) VALUES (?,?,?,?)',(k,request,'dispatched','cache' if cached else 'backend'))
                attempt=cursor.lastrowid
                self.db.execute("UPDATE commands SET state='executing' WHERE id=?",(request,))
            hook('dispatched')
            started=time.perf_counter()
            try:
                value=list(self.cache[k]) if cached else list(self.backend.evaluate(group,json.loads(x)))
                length=self.spec.objectives if group=='F' else self.spec.constraints_per_group
                if len(value)!=length or any(not math.isfinite(v) for v in value):
                    with self.db:
                        self.set('status','implementation_error')
                        self.db.execute("UPDATE attempts SET state='invalid_receipt' WHERE id=?",(attempt,))
                    raise ValueError('backend contract violation')
                value=encode(value)
            except Exception:
                with self.db:
                    if self.get('status')!='implementation_error': self.set('status','infrastructure_interrupted')
                    self.event('backend_error',dict(request=request,attempt=attempt,status=self.get('status')))
                raise
            hook('returned')
            with self.db:
                self.db.execute("UPDATE attempts SET state='receipt_saved',value=? WHERE id=?",(value,attempt))
                self.db.execute("UPDATE purchases SET state='ready',value=? WHERE k=?",(value,k))
                self.event('receipt',dict(attempt=attempt,source='cache' if cached else 'backend',seconds=time.perf_counter()-started))
            hook('receipt_saved')
        hook('before_commit')
        with self.db:
            response=[]
            for x in json.loads(row[1]):
                k=self.key(group,x)
                g,coords,value=self.db.execute('SELECT g,x,value FROM purchases WHERE k=?',(k,)).fetchone()
                self.db.execute('INSERT OR IGNORE INTO observations VALUES (?,?,?,?)',(k,g,coords,value))
                response.append(dict(point=x,value=json.loads(value)))
            result=dict(group=group,results=response,terminal=bool(row[2]))
            self.db.execute("UPDATE commands SET state='committed',response=? WHERE id=?",(encode(result),request))
            if row[2]: self.set('status','budget_terminated')
            archive=self.archive(); ticks=self.accounting()['ticks']
            if archive and self.get('first_feasible') is None: self.set('first_feasible',encode(dict(request=request,ticks=ticks)))
            self.event('committed',dict(request=request,ticks=ticks,archive=archive,terminal=bool(row[2])))
        if self.cache is not None:
            for k,value in self.db.execute("SELECT k,value FROM purchases WHERE request=?",(request,)):
                self.cache[k]=json.loads(value)
        return result

    def initialize(self,points,*,hook=lambda stage:None):
        points=self.spec.normalize(points)
        if len(points)!=20 or len(set(points))!=20 or min(self.budgets.values())<20: raise ValueError('20 distinct initialization points and budgets required')
        identity=fingerprint(points)
        if self.get('initial_points') not in (None,identity): raise ValueError('initialization changed')
        with self.db: self.set('initial_points',identity)
        for g in 'FME': self.execute('init-'+g,g,points,_initial=True,hook=hook)
        with self.db: self.set('initialized','1')

    def stop(self):
        if self.get('status')!='running' or self.db.execute("SELECT 1 FROM commands WHERE state!='committed'").fetchone(): raise Unresolved('cannot stop pending run')
        with self.db: self.set('status','stopped'); self.event('stop',{})

    def audit(self):
        if self.db.execute('PRAGMA integrity_check').fetchone()[0]!='ok': raise ValueError('database integrity')
        for g,v in self.accounting()['logical'].items():
            if sum(v.values())>self.budgets[g]: raise ValueError('budget exceeded')
        for k,g,x,value in self.db.execute('SELECT k,g,x,value FROM observations'):
            p=self.db.execute('SELECT g,x,value,state,request FROM purchases WHERE k=?',(k,)).fetchone()
            if not p or p[:3]!=(g,x,value) or p[3]!='ready': raise ValueError('observation provenance')
            if self.db.execute('SELECT state FROM commands WHERE id=?',(p[4],)).fetchone()[0]!='committed': raise ValueError('uncommitted label exposed')
        if self.get('status')=='implementation_error': return 'implementation_error'
        if self.db.execute("SELECT 1 FROM attempts WHERE state='dispatched'").fetchone(): return 'unresolved'
        if self.db.execute("SELECT 1 FROM commands WHERE state!='committed'").fetchone(): return 'interrupted'
        return 'consistent'

    def replay_unknown(self,request):
        """Trusted recovery operation; enabled only in a preconfigured deterministic fixture."""
        if not self.replay_limit or not getattr(self.backend,'safe_to_repeat',False): raise Unresolved('replay disabled')
        if self.get('status')=='implementation_error': raise Unresolved('implementation error')
        if self.db.execute("SELECT 1 FROM attempts WHERE request=? AND state='unknown'",(request,)).fetchone(): raise Unresolved('replay allowance exhausted')
        if not self.db.execute("SELECT 1 FROM attempts WHERE request=? AND state='dispatched'",(request,)).fetchone(): raise ValueError('no unknown request')
        with self.db:
            self.db.execute("UPDATE attempts SET state='unknown' WHERE request=? AND state='dispatched'",(request,))
            self.set('status','running'); self.event('authorized_engineering_replay',dict(request=request))
        return self.resume(request)

    def export(self):
        """Consistent, non-overwriting audit snapshot, including pending attempts."""
        audit_status=self.audit()
        number=self.db.execute('SELECT count(*) FROM events').fetchone()[0]
        path=self.directory/f'export-{number}.sqlite'
        if path.exists(): raise ValueError('snapshot already exists')
        target=sqlite3.connect(path)
        try: self.db.backup(target)
        finally: target.close()
        data=dict(schema_version=1,identity=json.loads(self.get('identity')),status=self.get('status'),
                  audit=audit_status,accounting=self.accounting(),archive=self.archive(),
                  first_feasible=self.get('first_feasible'),database_sha256=hashlib.sha256(path.read_bytes()).hexdigest())
        path.with_suffix('.json').write_text(encode(data)+'\n',encoding='utf-8')
        return data
