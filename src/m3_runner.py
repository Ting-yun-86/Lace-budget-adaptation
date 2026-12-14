"""Durable trusted orchestration for hand-written acceptance controllers only.

A policy call here is NOT isolated. Generated/untrusted code is forbidden until
an independently accepted OS runner is connected. Long operations retain M1/M2
transactions and receipts; this module never wraps them in an outer transaction.
"""
import json
import hashlib
import platform
from pathlib import Path
from .m3_compute import Compute
from .m1 import encode, fingerprint, Unresolved
from .m3_contracts import command, json_memory
from .m3_operations import Operations
from .m3_views import Views
from .m3_sdk import SDK, initial_rng, restore_rng, list_state


def read_record(db, key):
    """Read a durable record without opening a new runner attempt during replay."""
    row = db.execute('SELECT body FROM m3_run WHERE k=?', (key,)).fetchone()
    if not row:
        return None
    value = json.loads(row[0])
    if key in ('checkpoint', 'identity', 'result'):
        if (not isinstance(value, dict) or set(value) != {'payload', 'sha256'}
                or not isinstance(value['payload'], dict)
                or fingerprint(value['payload']) != value['sha256']):
            raise ValueError('checkpoint_integrity')
        return value['payload']
    return value


def terminal_binding(executor, identity, result):
    """Bind the sealed result to the actual ledger, initial design and policy."""
    return fingerprint([identity, executor.get('identity'), executor.get('initial_points'),
                        executor.get('m2_identity'), read_record(executor.db, 'policy_binding'),
                        executor.get('status'), result])


def policy_binding(policy):
    source = getattr(policy, 'source', None)
    return fingerprint(source if source is not None else type(policy).__module__ + '.' + type(policy).__qualname__)


class Runner:
    def __init__(self, executor, surrogates, identity, seed, aware=False):
        if surrogates.e is not executor or surrogates.db is not executor.db:
            raise ValueError('runner_service_mismatch')
        self.e, self.s, self.db = executor, surrogates, executor.db
        self.v, self.ops = Views(executor), Operations(executor, surrogates)
        self.compute = Compute(self.db)
        self.aware = aware
        runtime=dict(python=platform.python_version(),source=hashlib.sha256(b''.join(p.read_bytes() for p in sorted(Path(__file__).parent.glob('*.py')))).hexdigest(),m2=executor.get('m2_identity'))
        self.identity = json_memory(dict(identity=identity, seed=seed, aware=aware,runtime=runtime))
        self.db.executescript('''
        CREATE TABLE IF NOT EXISTS m3_attempts(id INTEGER PRIMARY KEY,identity TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS m3_decision_integrity(seq INTEGER PRIMARY KEY,sha TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS m3_run(k TEXT PRIMARY KEY,body TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS m3_pending(seq INTEGER PRIMARY KEY,body TEXT NOT NULL,receipt TEXT);
        ''')
        old = self.get('identity')
        if old is not None and old != self.identity: raise ValueError('runner_identity_changed')
        with self.db: self.attempt_id=self.db.execute('INSERT INTO m3_attempts(identity) VALUES (?)',(encode(self.identity),)).lastrowid
        if old is None:
            with self.db:
                self.put('identity', self.identity)
                self.put('checkpoint', dict(seq=0, memory=None, rng=initial_rng(seed), receipt=None,
                    state='POLICY_INITIALIZING', identity=self.identity, resources=self.resources()))

    def get(self, key):
        return read_record(self.db, key)

    def put(self, key, value):
        if key in ('checkpoint','identity','result'):
            value=dict(payload=value,sha256=fingerprint(value))
        self.db.execute('INSERT OR REPLACE INTO m3_run VALUES (?,?)', (key,encode(value)))

    def resources(self):
        return dict(compute=self.compute.snapshot(),accounting=self.e.accounting(),
            fits=[list(r) for r in self.db.execute('SELECT id,state,seconds,steps FROM m2_fits ORDER BY rowid')],
            active=list(self.db.execute('SELECT g,id FROM m2_active ORDER BY g')),
            observation_commit=self.db.execute("SELECT coalesce(max(id),0) FROM events WHERE kind='committed'").fetchone()[0],
            aliases=[list(r) for r in self.db.execute('SELECT kind,raw,alias FROM m3_aliases ORDER BY rowid')])

    def view(self):
        result = self.v.project(self.aware)
        snapshot = self.v.alias('snapshot', self.s.snapshot())
        models = []
        for (raw,) in self.db.execute('SELECT id FROM m2_models ORDER BY rowid'):
            m = self.s.model(raw)
            models.append(dict(model=self.v.alias('model',raw), group=m['group'], mode=m['mode'], kind=m['kind']))
        result['observations'] = dict(points=result['observations'], snapshot=snapshot,
            models=models, previous=self.get('checkpoint')['receipt'])
        return result

    def initialize(self, policy, hook=lambda stage:None):
        binding=policy_binding(policy)
        if self.get('policy_binding') not in (None,binding): raise ValueError('policy_source_changed')
        with self.db: self.put('policy_binding',binding)
        cp = self.get('checkpoint')
        if cp['state'] != 'POLICY_INITIALIZING': return
        v = self.view(); rng = restore_rng(cp['rng'])
        ticket=self.compute.begin('policy','initialize')
        memory = json_memory(policy.initialize(v['spec_view'],v['observations'],v['budget_view'],rng))
        self.compute.finish(ticket,getattr(policy,"last_cpu",None))
        cp.update(memory=memory,rng=list_state(rng.getstate()),state='READY',resources=self.resources())
        hook('before_initialize_checkpoint')
        with self.db: self.put('checkpoint', cp)
        hook('after_initialize_checkpoint')

    def dispatch(self, decision, hook):
        c, op = decision['command'], decision['operation_id']
        if fingerprint(c) != decision['payload_hash']: raise ValueError('payload_integrity')
        kind = c['type']
        if kind == 'EVALUATE':
            r = self.e.execute(op,c['group'],c['points'],hook=hook)
            return dict(status='evaluated',group=r['group'],executed_count=len(r['results']),terminal=r['terminal'])
        if kind == 'FIT':
            snapshot = self.v.resolve('snapshot',c['snapshot'])
            source = self.v.resolve('model',c['source']) if c['source'] else None
            # Bind long-operation request and persist even a rejected resource receipt.
            prior = self.db.execute('SELECT receipt FROM m3_pending WHERE seq=?',(decision['seq'],)).fetchone()[0]
            if prior is not None: return json.loads(prior)
            r = self.s.fit(op,snapshot,c['group'],c['mode'],source)
            if r['status'] in ('interrupted','timeout','training_failed'):
                raise Unresolved('training_requires_classification')
            return dict(status=r['status'],model=self.v.alias('model',r['model_id']) if r['model_id'] else None)
        return self.ops.short(op,kind,self.v.resolve('model',c['model']) if kind=='ACTIVATE' else c['reason'],hook)

    def _policy_checkpoint(self, policy):
        if self.get('fault') is not None: raise Unresolved('terminal_fault')
        if self.get('policy_binding') != policy_binding(policy): raise ValueError('policy_source_changed')
        cp = self.get('checkpoint')
        if cp['identity'] != self.identity: raise ValueError('checkpoint_identity')
        return cp

    def step(self, policy, hook=lambda stage: None):
        cp = self._policy_checkpoint(policy)
        if cp['state'] in ('FINALIZING','SEALED_COMPLETED'): return False
        if cp['state'] != 'READY': raise Unresolved('not_ready')
        seq = cp['seq']+1
        if seq > 20000: raise ValueError('operation_resource_limit')
        row = self.db.execute('SELECT body,receipt FROM m3_pending WHERE seq=?',(seq,)).fetchone()
        if row is None:
            actual=self.resources()
            for key in ('accounting','fits','active','observation_commit'):
                if encode(actual[key])!=encode(cp['resources'][key]):
                    raise ValueError('checkpoint_resource_mismatch')
            v = self.view(); rng = restore_rng(cp['rng'])
            ticket=self.compute.begin('policy',f'decision-{seq}')
            response = policy.step(v['spec_view'],v['observations'],v['budget_view'],cp['memory'],SDK(self.s,self.v,seq),rng)
            self.compute.finish(ticket,getattr(policy,"last_cpu",None))
            if type(response) not in (list, tuple) or len(response) != 2:
                raise ValueError('step_result')
            c, memory = response
            c = command(c,self.e.spec)
            # Resolve ownership before any side effect/staging.
            if c['type']=='FIT':
                self.v.resolve('snapshot',c['snapshot'])
                if c['source']: self.v.resolve('model',c['source'])
            if c['type']=='ACTIVATE': self.v.resolve('model',c['model'])
            decision = dict(seq=seq,operation_id=f'op_{seq:06d}',command=c,payload_hash=fingerprint(c),
                memory_next=json_memory(memory),rng_next=list_state(rng.getstate()))
            hook('before_decision_saved')
            with self.db:
                self.db.execute('INSERT INTO m3_pending VALUES (?,?,NULL)',(seq,encode(decision)))
                self.db.execute('INSERT INTO m3_decision_integrity VALUES (?,?)',(seq,fingerprint(decision)))
            hook('decision_saved')
        else:
            decision=json.loads(row[0])
            digest=self.db.execute('SELECT sha FROM m3_decision_integrity WHERE seq=?',(seq,)).fetchone()
            if not digest or digest[0]!=fingerprint(decision): raise ValueError('decision_integrity')
        if decision['seq']!=seq or decision['operation_id']!=f'op_{seq:06d}': raise ValueError('decision_binding')
        result = self.dispatch(decision,hook)
        hook('service_committed')
        with self.db:
            old=self.db.execute('SELECT receipt FROM m3_pending WHERE seq=?',(seq,)).fetchone()[0]
            if old is not None and json.loads(old)!=result: raise ValueError('receipt_mismatch')
            self.db.execute('UPDATE m3_pending SET receipt=? WHERE seq=?',(encode(result),seq))
        hook('before_checkpoint')
        cp.update(seq=seq,memory=decision['memory_next'],rng=decision['rng_next'],receipt=result,
            state='FINALIZING' if result.get('terminal') or result['status']=='stopped' else 'READY',resources=self.resources())
        with self.db: self.put('checkpoint',cp)
        return cp['state']=='READY'

    def finalize(self, policy):
        cp = self._policy_checkpoint(policy)
        if cp['state']=='SEALED_COMPLETED':
            from .m3_metrics import replay
            if not replay(self.e)['completed']: raise Unresolved('incomplete_seal')
            return self.get('result')
        if cp['state']!='FINALIZING': raise Unresolved('not_finalizing')
        observations=self.v.project(self.aware)['observations']
        ticket=self.compute.begin('policy','finalize')
        proposals=json_memory(policy.finalize(observations,cp['memory']))
        self.compute.finish(ticket,getattr(policy,"last_cpu",None))
        if type(proposals)!=list or any(type(p) is not str for p in proposals): raise ValueError('proposal_ids')
        for p in proposals: self.v.resolve('point',p)
        from .m3_metrics import certified_hv
        result=dict(status='completed',raw_hv=certified_hv(self.e,[2.,2.]),Q=None,accounting=self.e.accounting())
        with self.db:
            cp['terminal_binding'] = terminal_binding(self.e, self.identity, result)
            self.put('result',result); cp['state']='SEALED_COMPLETED'; cp['resources']=self.resources(); self.put('checkpoint',cp)
        return result

    def run(self,policy,hook=lambda stage:None):
        """Persist terminal classification without deriving failure from quality.

        Only enumerated candidate contract violations receive U=0. Unknown
        exceptions, worker exits and watchdogs remain unresolved. Integrity or
        trusted-backend violations pause the implementation, never the candidate.
        """
        previous=self.get('fault')
        if previous is not None: return previous
        try:
            self.initialize(policy)
            while self.step(policy,hook): pass
            return self.finalize(policy)
        except (ValueError, TypeError, Unresolved) as exc:
            reason=str(exc)
            candidate={'step_result','command_type','command_fields','memory_depth','integer_range',
                'nonfinite','memory_type','memory_size','batch_size','coordinate_type',
                'group','fit_mode','transfer_group','snapshot','source','model','stop_reason',
                'proposal_ids','dimension','coordinate','unknown_handle'}
            integrity=('integrity','mismatch','identity','backend contract violation')
            status=('algorithm_failed' if isinstance(exc,ValueError) and reason in candidate
                    else 'implementation_error' if isinstance(exc,ValueError) and any(x in reason for x in integrity)
                    else 'unresolved')
            result=dict(status=status,raw_hv=None,Q=None,U=0 if status=='algorithm_failed' else None,
                        accounting=self.e.accounting())
            with self.db:
                self.put('fault',result)
                self.e.event('m3_fault',dict(status=status,reason=reason,attempt=self.attempt_id))
            return result
