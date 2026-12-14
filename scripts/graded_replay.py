"""Reconstruct every PIL action using saved receipts and forecast transcripts.

Replay never loads a prediction network or calls the oracle. Aliases are
resolved in the order they were introduced, before exposing a new label.
"""
import json
import math

from design.graded_controller import archive_ids, unpack
from design.graded_sampling import initial_points
from scripts.engine_audit import require
from src.m1 import encode, fingerprint
from src.m3_metrics import replay
from src.m3_runner import read_record, policy_binding
from src.m3_sdk import initial_rng, list_state, restore_rng


class ForecastTape:
    def __init__(self, db):
        self.by_call = {}
        for seq,n,payload,out,status in db.execute('SELECT * FROM m3_predictions ORDER BY seq,n'):
            require(status=='committed' and out is not None,'open_prediction')
            self.by_call[seq,n] = (payload,json.loads(out))
        self.charges = []
        self.seq = 0
        self.count = 0

    def step(self, seq):
        self.seq, self.count = seq,0

    def predict(self, alias, points):
        self.count+=1
        key = (self.seq,self.count)
        require(key in self.by_call, 'prediction_not_purchased')
        payload, values = self.by_call.pop(key)
        require(payload==encode([alias,points]) and len(points)==len(values) and
                all(math.isfinite(x) for x in values), 'transcript_drift')
        self.charges.append(len(values))
        return values


class Timeline:
    def __init__(self, engine, models, history):
        self.db = engine.db
        self.engine = engine
        self.service = models
        self.events = iter(history['events'])
        self.last = None
        self.candidates = {}
        self.registry = []
        self.active = {}
        self.at = 0
        self.receipts = {k:(g,x,json.loads(body)) for k,g,x,body in self.db.execute(
            'SELECT k,g,x,body FROM m2_predictions')}
        self.aliases = {(k,a):raw for k,raw,a in self.db.execute('SELECT * FROM m3_aliases')}

    def buy(self, op, group, points):
        record = self.db.execute('SELECT response FROM commands WHERE id=? AND state=?',
                                 (op,'committed')).fetchone()
        require(record and record[0],'missing_purchase')
        response = json.loads(record[0])
        results = response['results']
        require(response['group']==group and not response['terminal'] and
                [r['point'] for r in results]==points, 'purchase_order')
        event = next(self.events)
        body, = self.db.execute("SELECT body FROM events WHERE id=? AND kind='committed'",
                                (event['event'],)).fetchone()
        require(json.loads(body)['request']==op, 'commit_alignment')
        for x,r in zip(points,results,strict=True):
            key=encode(x)
            if group=='F':
                require(key not in self.candidates, 'duplicate_f')
                alias = 'point_%06d'%(len(self.candidates)+1)
                require(self.aliases['point',alias]==key, 'point_alias')
                self.candidates[key]=dict(x=x,point_id=alias,values={},mask=dict.fromkeys('FME',False))
            item = self.candidates[key]
            require(not item['mask'][group], 'second_purchase')
            if group in 'ME':
                k=self.engine.key(group,x)
                g,raw,forecast=self.receipts.pop(k)
                require((g,raw)==(group,key) and forecast['known_mask']==item['mask']
                        and forecast['commit_seq']==self.last['event'], 'prepurchase_mask')
                if op.startswith('init-'):
                    require(forecast['reason']=='initialization' and forecast['model_id'] is None,
                            'retrospective_initial_forecast')
                else:
                    require(forecast['model_id']==self.active[group] and forecast['reason'] is None and
                            math.isfinite(forecast['prediction']) and
                            (forecast['prediction']<=0) is forecast['predicted_feasible'],
                            'prepurchase_model')
            item['mask'][group]=True
            item['values'][group]=r['value']
        self.last=event
        if op=='init-E' or not op.startswith('init-'):
            self.at+=1
        return dict(status='evaluated',group=group,executed_count=len(results),terminal=False)

    def projection(self, previous):
        return dict(points=list(self.candidates.values()),models=self.registry,
                    snapshot='snapshot_%06d'%self.at,previous=previous)

    def commit(self, op, cmd):
        typ=cmd['type']
        if typ=='EVALUATE':
            return self.buy(op,cmd['group'],cmd['points'])
        if typ=='FIT':
            group=cmd['group']
            alias = 'model_%06d'%(len(self.registry)+1)
            key = self.aliases['model',alias]
            saved = self.service.model(key)
            snapshot = self.aliases['snapshot',cmd['snapshot']]
            fit = self.db.execute('SELECT payload,result FROM m2_fits WHERE id=?',(op,)).fetchone()
            require(fit is not None and json.loads(fit[0])==[snapshot,group,'independent',None]
                    and json.loads(fit[1])==dict(status='registered',model_id=key), 'fit_receipt')
            require(saved['group']==group and saved['mode']=='independent' and
                    saved['source_M_id'] is None and saved['snapshot']==snapshot and
                    saved['commit_seq']==self.last['event'] and
                    saved['sample_count']==sum(p['mask'][group] for p in self.candidates.values()),
                    'fit_scope')
            original = self.service.observation_snapshot(snapshot)
            require(original['commit_seq']==self.last['event'] and
                    len(original['rows'])==len(self.candidates) and
                    [encode(p['point']) for p in original['rows']]==sorted(self.candidates),
                    'snapshot_scope')
            for p in original['rows']:
                item = self.candidates[encode(p['point'])]
                require(item['values']==p['values'] and item['mask']==p['mask'], 'snapshot_leak')
            self.registry.append(dict(model=alias,group=group,mode='independent',kind=saved['kind']))
            return dict(status='registered',model=alias)
        if typ=='ACTIVATE':
            value = self.aliases['model',cmd['model']]
            model = self.service.model(value)
            self.active[model['group']]=value
            expected=dict(status='activated')
        else:
            require(typ=='STOP' and cmd['reason']=='strategy_stop', 'terminal_action')
            value=cmd['reason']
            expected=dict(status='stopped')
        payload, res=self.db.execute('SELECT payload,result FROM m3_receipts WHERE id=?',(op,)).fetchone()
        require(json.loads(payload)==[typ,value] and json.loads(res)==expected, 'operation_receipt')
        return expected


def replay_controller(engine, models, controller):
    db=engine.db
    score = replay(engine)
    cp = read_record(db,'checkpoint')
    require(score['completed'] and read_record(db,'policy_binding')==policy_binding(controller)
            and cp['identity']['seed']==controller.seed and not cp['identity']['aware'],
            'wrong_sealed_controller')
    tape=ForecastTape(db)
    history=Timeline(engine,models,score)
    points=initial_points(controller.seed)
    for g in 'FME':
        history.buy('init-'+g,g,points)
    rng=restore_rng(initial_rng(controller.seed))
    spec=dict(dimension=10,objectives=2,cost_ratio=5)
    mem=controller.initialize(spec,history.projection(None),None,rng)
    previous=None
    curve=[]
    hashes=[]
    seq=0
    for i,payload,receipt,checksum in db.execute(
            'SELECT p.seq,p.body,p.receipt,i.sha FROM m3_pending p '
            'JOIN m3_decision_integrity i ON i.seq=p.seq ORDER BY p.seq'):
        require(i==seq+1, 'operation_gap')
        seq=i
        tape.step(seq)
        cmd,mem=controller.step(spec,history.projection(previous),None,mem,tape,rng)
        op='op_%06d'%seq
        expected=dict(seq=seq,operation_id=op,command=cmd,payload_hash=fingerprint(cmd),
                      memory_next=mem,rng_next=list_state(rng.getstate()))
        require(fingerprint(expected)==checksum and payload==encode(expected),'decision_replay')
        if len(mem['rounds'])>len(curve):
            detail=mem['rounds'][-1]
            require(detail['t']==len(curve)+1,'closed_round')
            _, f, m, e=unpack(history.projection(previous))
            ids=archive_ids(f,m,e)
            curve.append(detail|dict(raw_hv=history.last['HV'], ticks=history.last['ticks'],
                                     archive_size=len(ids),
                                     feasible=sum(int(e[j]<=0 and m[j]<=0) for j in e)))
        previous=history.commit(op,cmd)
        require(encode(previous)==receipt,'receipt_replay')
        hashes.append(checksum)
    require(seq==cp['seq'] and mem==cp['memory'] and previous==dict(status='stopped') and
            list_state(rng.getstate())==cp['rng'] and not tape.by_call and not history.receipts and
            next(history.events,None) is None and len(curve)==20 and len(history.registry)==20 and
            curve[-1]['raw_hv']==score['final_hv'], 'controller_incomplete')
    controller.finalize(history.projection(previous)['points'],mem)
    return dict(decision_sha256=fingerprint(hashes), forecast_calls=len(tape.charges),
                forecast_points=sum(tape.charges), rounds=curve, operations=seq,
                probe=mem['probe'], initial_hv=score['events'][2]['HV'])


def pilot_record(task, summary, trace):
    """Strict input to the predeclared decision rule, including the G00 shadow."""
    arm=task['group']
    keys = ['t','m_pass','raw_hv']
    if arm=='G00':
        keys.append('shadow_e')
    return dict(problem=task['problem'],seed=task['seed'],group=arm,status=summary['status'],
                initial_design=summary['initial_design'],replay_verified=summary['replay_verified'],
                initial_hv=trace['initial_hv'],rounds=[
                    {k:r[k] for k in keys}|{'e_selected':r['e_ids']} for r in trace['rounds']])
