"""Trusted M2 model registry and pre-purchase diagnostics, backed by M1's ledger.

This is a service boundary, not a sandbox for untrusted generated Python (M3).
"""
import hashlib
import importlib.metadata
import json
import math
import multiprocessing
from pathlib import Path
import platform
import time

from .m1 import encode, fingerprint, Unresolved


class Surrogates:
    VERSION='m2-v1'
    def __init__(self,executor,seed=0):
        self.e=executor; self.db=executor.db; self.seed=seed
        if type(seed)!=int or executor.spec.constraints_per_group!=1:
            raise ValueError('M2 requires integer seed and one scalar constraint per group')
        self.db.executescript('''
        CREATE TABLE IF NOT EXISTS m2_refusals(id TEXT PRIMARY KEY,payload TEXT NOT NULL,result TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS m2_snapshots(id TEXT PRIMARY KEY,body TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS m2_fits(id TEXT PRIMARY KEY,payload TEXT NOT NULL,state TEXT NOT NULL,result TEXT,seconds REAL NOT NULL,steps INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS m2_models(id TEXT PRIMARY KEY,body TEXT NOT NULL,sha TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS m2_active(g TEXT PRIMARY KEY,id TEXT NOT NULL REFERENCES m2_models(id));
        CREATE TABLE IF NOT EXISTS m2_predictions(k TEXT PRIMARY KEY,request TEXT NOT NULL,g TEXT NOT NULL,x TEXT NOT NULL,body TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS m2_joint(x TEXT PRIMARY KEY,request TEXT NOT NULL,body TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS m2_feedback(id INTEGER PRIMARY KEY,body TEXT NOT NULL);
        ''')
        try: torch_version=importlib.metadata.version('torch')
        except importlib.metadata.PackageNotFoundError: torch_version='unavailable'
        identity=encode(dict(version=self.VERSION,seed=seed,implementation=self.code_hash(),
                             python=platform.python_version(),torch=torch_version))
        if executor.get('m2_identity') not in (None,identity): raise ValueError('M2 identity changed')
        with self.db:
            executor.set('m2_identity',identity); executor.set('m2_required','1')
        executor.prediction_service=self

    @staticmethod
    def code_hash():
        return hashlib.sha256(Path(__file__).read_bytes()+Path(__file__).with_name('m2_network.py').read_bytes()).hexdigest()

    def idle(self):
        if self.e.get('status')!='running': raise Unresolved('run not running')
        if self.db.execute("SELECT 1 FROM commands WHERE state!='committed'").fetchone(): raise Unresolved('pending evaluation')
        if self.db.execute("SELECT 1 FROM m2_fits WHERE state='training'").fetchone(): raise Unresolved('training outcome pending; explicit resolution required')

    def snapshot(self):
        self.idle()
        if self.e.get('initialized')!='1': raise ValueError('initialization incomplete')
        rows={}
        for k,g,x,value in self.db.execute('SELECT k,g,x,value FROM observations ORDER BY x,g'):
            row=rows.setdefault(x,dict(point=json.loads(x),mask={a:False for a in 'FME'},values={},label_refs={}))
            row['mask'][g]=True; row['values'][g]=json.loads(value); row['label_refs'][g]=k
        seq=self.db.execute("SELECT coalesce(max(id),0) FROM events WHERE kind='committed'").fetchone()[0]
        body=dict(spec=self.e.spec.__dict__,commit_seq=seq,rows=list(rows.values()))
        key=fingerprint(body)
        with self.db: self.db.execute('INSERT OR IGNORE INTO m2_snapshots VALUES (?,?)',(key,encode(body)))
        return key

    def observation_snapshot(self,key):
        row=self.db.execute('SELECT body FROM m2_snapshots WHERE id=?',(key,)).fetchone()
        if not row: raise ValueError('unknown local snapshot')
        body=json.loads(row[0])
        if fingerprint(body)!=key: raise ValueError('snapshot integrity')
        return body

    def model(self,key):
        row=self.db.execute('SELECT body,sha FROM m2_models WHERE id=?',(key,)).fetchone()
        if not row: raise ValueError('unknown local model')
        if hashlib.sha256(row[0].encode()).hexdigest()!=row[1]: raise ValueError('model integrity')
        return json.loads(row[0])

    def fit_M(self,request,snapshot): return self.fit(request,snapshot,'M')

    def fit_E(self,request,snapshot,mode='independent',source_M_id=None):
        return self.fit(request,snapshot,'E',mode,source_M_id)

    def fit(self,request,snapshot,group,mode='independent',source_M_id=None):
        if group not in 'ME' or len(group)!=1 or mode not in ('independent','transfer'): raise ValueError('fit configuration')
        if mode=='transfer' and group!='E': raise ValueError('only M to E transfer')
        if not isinstance(request,str) or not request: raise ValueError('fit request')
        if mode=='independent' and source_M_id is not None: raise ValueError('unexpected source')
        payload=encode([snapshot,group,mode,source_M_id])
        refused=self.db.execute('SELECT payload,result FROM m2_refusals WHERE id=?',(request,)).fetchone()
        if refused:
            if refused[0]!=payload: raise ValueError('fit ID content mismatch')
            return json.loads(refused[1])
        old=self.db.execute('SELECT payload,state,result FROM m2_fits WHERE id=?',(request,)).fetchone()
        if old:
            if old[0]!=payload: raise ValueError('fit ID content mismatch')
            if old[1]=='training': raise Unresolved('unknown training outcome; no automatic replay')
            return json.loads(old[2])
        self.idle()
        data=self.observation_snapshot(snapshot)
        selected=[r for r in data['rows'] if r['mask'][group]]
        y=[r['values'][group][0] for r in selected]
        source=None
        if mode=='transfer' and len(y)>=8 and len(set(y))>1:
            if source_M_id is None: raise ValueError('explicit neural M source required')
            source=self.model(source_M_id)
            if source['group']!='M' or source['kind']!='neural' or source['commit_seq']>data['commit_seq']:
                raise ValueError('invalid transfer source')
        counts,seconds,steps=self.db.execute('SELECT count(*),coalesce(sum(seconds),0),coalesce(sum(steps),0) FROM m2_fits').fetchone()
        if counts>=40 or seconds>=600 or steps>=4000:
            result=dict(status='resource_limit',model_id=None)
            # Persist refusals separately: they consume no accepted-fit quota.
            with self.db:
                self.db.execute('INSERT INTO m2_refusals VALUES (?,?,?)',(request,payload,encode(result)))
            return result
        with self.db:
            self.db.execute('INSERT INTO m2_fits VALUES (?,?,?,?,?,?)',(request,payload,'training',None,0,0))
            self.e.event('training_requested',dict(request=request,snapshot=snapshot,group=group,mode=mode))
        if len(y)<8: return self.finish(request,'insufficient_data',None,0,0)
        mean=sum(y)/len(y); std=math.sqrt(sum((v-mean)**2 for v in y)/len(y))
        scale=max(std,1e-12*max(1,abs(mean)))
        training_data=[[r['point'],r['values'][group]] for r in selected]
        auxiliary_data=[[r['point'],r['values']['M']] for r in data['rows'] if r['mask']['M']] if source else []
        training_hash=fingerprint([training_data,auxiliary_data])
        model=dict(kind='constant' if len(set(y))==1 else 'neural',group=group,mode=mode,
                   dimension=self.e.spec.dimension,mean=mean,scale=scale,snapshot=snapshot,
                   commit_seq=data['commit_seq'],sample_count=len(y),source_M_id=source_M_id,
                   training_data_hash=training_hash,
                   seed=int(fingerprint([self.seed,training_hash,group,mode,source['weights'] if source else None])[:8],16),
                   python=platform.python_version(),implementation=self.code_hash())
        elapsed=0; actual_steps=0
        if model['kind']=='constant': model['constant']=y[0]
        else:
            if steps+100>4000: return self.finish(request,'resource_limit',None,0,0)
            deadline=min(120.0,600-seconds)
            # Reserve worst-case compute before starting. A dead parent cannot give free retries.
            with self.db: self.db.execute('UPDATE m2_fits SET seconds=?,steps=100 WHERE id=?',(deadline,request))
            observed_m=[r for r in data['rows'] if r['mask']['M']]
            job=dict(model,x=[r['point'] for r in selected],y=y,source=source,
                     mx=[r['point'] for r in observed_m],my=[r['values']['M'][0] for r in observed_m])
            from .m2_network import train_worker
            getattr(self,'fault_hook',lambda stage:None)('training_reserved')
            context=multiprocessing.get_context('spawn'); reader,writer=context.Pipe(duplex=False)
            process=context.Process(target=train_worker,args=(writer,job),daemon=True)
            start=time.perf_counter()
            try:
                process.start(); writer.close()
                getattr(self,'fault_hook',lambda stage:None)('worker_started')
                if not reader.poll(deadline):
                    process.terminate(); process.join()
                    return self.finish(request,'timeout',None,min(deadline,time.perf_counter()-start),100)
                result=reader.recv()
                elapsed=time.perf_counter()-start
                if 'error' in result: return self.finish(request,'training_failed',None,elapsed,100)
                model.update(result); actual_steps=result['steps']
            except Exception:
                # Leave durable training state for explicit audit, never silently retry.
                raise
            finally:
                reader.close(); writer.close()
                if process.pid:
                    process.join(timeout=2)
                    if process.is_alive(): process.terminate(); process.join()
        # SQLite stores the complete immutable weights as JSON: publication and registry
        # are one FULL-synchronous transaction; no pickle or orphan artifact window.
        body=encode(model); key=fingerprint([request,body])
        with self.db:
            self.db.execute('INSERT INTO m2_models VALUES (?,?,?)',(key,body,hashlib.sha256(body.encode()).hexdigest()))
            return self.finish(request,'registered',key,elapsed,actual_steps)

    def finish(self,request,status,key,seconds,steps):
        result=dict(status=status,model_id=key)
        # May be called inside model publication transaction; no nested context commit.
        self.db.execute('UPDATE m2_fits SET state=?,result=?,seconds=?,steps=? WHERE id=?',
                        (status,encode(result),seconds,steps,request))
        self.e.event('training_finished',dict(request=request,**result,seconds=seconds,steps=steps))
        self.db.commit()
        return result

    def resolve_interrupted_fit(self,request):
        row=self.db.execute('SELECT state,seconds,steps FROM m2_fits WHERE id=?',(request,)).fetchone()
        if not row or row[0]!='training': raise ValueError('no pending training')
        return self.finish(request,'interrupted',None,row[1],row[2])

    def activate(self,key):
        self.idle(); model=self.model(key)
        with self.db:
            self.db.execute('INSERT OR REPLACE INTO m2_active VALUES (?,?)',(model['group'],key))
            self.e.event('model_activated',dict(group=model['group'],model_id=key))

    def predict(self,key,points):
        from .m2_network import predict
        points=self.e.spec.normalize(points)
        if not points: return []
        values=predict(self.model(key),points)
        if any(not math.isfinite(v) for v in values): raise ValueError('nonfinite prediction')
        return values

    def freeze(self,request,group,points,new,initial=False):
        """Called ONLY by M1 inside its prepare transaction, before any cache lookup."""
        if self.db.execute("SELECT 1 FROM m2_fits WHERE state='training'").fetchone(): raise Unresolved('training pending')
        active=dict(self.db.execute('SELECT g,id FROM m2_active'))
        forecasts={g:self.predict(key,points) for g,key in active.items()} if not initial else {}
        seq=self.db.execute("SELECT coalesce(max(id),0) FROM events WHERE kind='committed'").fetchone()[0]
        observation_hash=fingerprint(list(self.db.execute('SELECT k,g,x,value FROM observations ORDER BY k')))
        by_point={encode(x):i for i,x in enumerate(points)}
        for k,g,x,_,_,_ in new:
            if g=='F': continue
            i=by_point[x]
            known=[a for (a,) in self.db.execute('SELECT g FROM observations WHERE x=?',(x,))]
            def entry(a):
                value=forecasts[a][i] if a in forecasts else None
                return dict(model_id=active.get(a) if not initial else None,prediction=value,
                            predicted_feasible=value<=0 if value is not None else None,
                            reason=None if value is not None else ('initialization' if initial else 'no_active_model'),
                            commit_seq=seq,observation_hash=observation_hash,known_mask={b:b in known for b in 'FME'})
            self.db.execute('INSERT INTO m2_predictions VALUES (?,?,?,?,?)',(k,request,g,x,encode(entry(g))))
            self.db.execute('INSERT OR IGNORE INTO m2_joint VALUES (?,?,?)',(x,request,encode({a:entry(a) for a in 'ME'})))

    def diagnostics(self,post_initialization=False):
        groups={g:dict(verified=0,valid_predictions=0,predicted_feasible_verified=0,false_feasible=0,
                       false_feasible_cost=0.0,pending=0,no_prediction={}) for g in 'ME'}
        for k,request,g,x,body in self.db.execute('SELECT * FROM m2_predictions'):
            pred=json.loads(body)
            if post_initialization and pred['reason']=='initialization': continue
            item=groups[g]; truth=self.db.execute('SELECT value FROM observations WHERE k=?',(k,)).fetchone()
            if not truth: item['pending']+=1; continue
            item['verified']+=1
            if pred['prediction'] is None:
                reason=pred['reason']; item['no_prediction'][reason]=item['no_prediction'].get(reason,0)+1
                continue
            item['valid_predictions']+=1
            if pred['predicted_feasible']:
                item['predicted_feasible_verified']+=1
                if any(v>0 for v in json.loads(truth[0])):
                    item['false_feasible']+=1
                    item['false_feasible_cost']+=1/self.e.spec.cost_ratio if g=='M' else 1
        for item in groups.values():
            den=item['predicted_feasible_verified']
            item['false_feasible_rate']=item['false_feasible']/den if den else None
            item['coverage']=item['valid_predictions']/item['verified'] if item['verified'] else None
        joint=dict(predicted_feasible_verified=0,false_feasible=0,early_disproved_incomplete=0)
        for x,request,body in self.db.execute('SELECT * FROM m2_joint'):
            pred=json.loads(body)
            if post_initialization and any(p['reason']=='initialization' for p in pred.values()): continue
            if not all(p['predicted_feasible'] is True for p in pred.values()): continue
            truth={g:json.loads(v) for g,v in self.db.execute("SELECT g,value FROM observations WHERE x=? AND g IN ('M','E')",(x,))}
            bad=any(v>0 for values in truth.values() for v in values)
            if len(truth)==2:
                joint['predicted_feasible_verified']+=1; joint['false_feasible']+=int(bad)
            elif bad: joint['early_disproved_incomplete']+=1
        den=joint['predicted_feasible_verified']; joint['false_feasible_rate']=joint['false_feasible']/den if den else None
        legacy=self.db.execute("SELECT count(*) FROM observations WHERE g IN ('M','E') AND k NOT IN (SELECT k FROM m2_predictions)").fetchone()[0]
        return dict(groups=groups,joint=joint,legacy_without_forecast=legacy,
                    scope='verified selected purchases; not population accuracy or causal policy attribution')

    def feedback(self,arm,final_hv):
        """Only standalone M2 fixtures can supply an external engineering HV."""
        if self.db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='m3_run'").fetchone():
            raise Unresolved('managed_feedback_requires_replay')
        return self._record_feedback(arm, final_hv)

    def _record_feedback(self,arm,final_hv):
        if arm not in ('F0','F1') or not math.isfinite(final_hv) or final_hv<0: raise ValueError('feedback')
        result=dict(final_hv=final_hv)
        if arm=='F1':
            result['diagnostics']=self.diagnostics()
            result['post_initialization']=self.diagnostics(True)
            result['cost_trajectory']=[dict(request=b['request'],ticks=b['ticks']) for (body,) in
                self.db.execute("SELECT body FROM events WHERE kind='committed' ORDER BY id") for b in [json.loads(body)]]
            result['cost']=self.e.accounting()['logical']
        with self.db:
            self.db.execute('INSERT INTO m2_feedback(body) VALUES (?)',(encode(dict(arm=arm,output=result)),))
            self.e.event('feedback_exported',dict(arm=arm,output_hash=fingerprint(result)))
        return result

    def audit(self):
        for (key,) in self.db.execute('SELECT id FROM m2_snapshots'): self.observation_snapshot(key)
        models = {}
        for (key,) in self.db.execute('SELECT id FROM m2_models'):
            # Each immutable model is hashed and decoded once per audit.
            models[key] = self.model(key)['group']
        for k,request,g,x,body in self.db.execute('SELECT * FROM m2_predictions'):
            if self.db.execute('SELECT request,g,x FROM purchases WHERE k=?',(k,)).fetchone()!=(request,g,x):
                raise ValueError('forecast purchase provenance')
            pred=json.loads(body)
            if pred['model_id'] is not None and models.get(pred['model_id']) != g:
                raise ValueError('forecast model provenance')
        return dict(evaluation=self.e.audit(),training_pending=bool(self.db.execute("SELECT 1 FROM m2_fits WHERE state='training'").fetchone()),
                    fits=self.db.execute('SELECT count(*) FROM m2_fits').fetchone()[0])
