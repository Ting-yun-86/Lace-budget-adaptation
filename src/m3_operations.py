"""Trusted short-operation receipts. Long evaluation/training remain in M1/M2.

Never wrap M1/M2 methods in an outer transaction: they commit internally.
"""
import json
from .m1 import encode,Unresolved
from .m3_contracts import json_memory, command


class Operations:
    def __init__(self,executor,surrogates):
        self.e=executor; self.s=surrogates; self.db=executor.db
        self.db.executescript('''
        CREATE TABLE IF NOT EXISTS m3_receipts(id TEXT PRIMARY KEY,payload TEXT NOT NULL,result TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS m3_decisions(seq INTEGER PRIMARY KEY,body TEXT NOT NULL,state TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS m3_checkpoints(seq INTEGER PRIMARY KEY,body TEXT NOT NULL);
        ''')

    def short(self,op_id,kind,value=None,hook=lambda stage:None):
        if type(op_id)!=str or not op_id: raise ValueError('operation_id')
        payload=encode([kind,value])
        old=self.db.execute('SELECT payload,result FROM m3_receipts WHERE id=?',(op_id,)).fetchone()
        if old:
            if old[0]!=payload: raise ValueError('operation_content_mismatch')
            return json.loads(old[1])
        if kind not in ('ACTIVATE','STOP'): raise ValueError('short_operation')
        self.s.idle()
        model=self.s.model(value) if kind=='ACTIVATE' else None
        if kind=='STOP' and value not in ('strategy_stop','converged','no_candidates'): raise ValueError('reason')
        result=dict(status='activated' if model else 'stopped')
        with self.db:
            if model:
                self.db.execute('INSERT OR REPLACE INTO m2_active VALUES (?,?)',(model['group'],value))
            else: self.e.set('status','stopped')
            self.e.event('m3_operation',dict(operation=op_id,kind=kind,value=value))
            self.db.execute('INSERT INTO m3_receipts VALUES (?,?,?)',(op_id,payload,encode(result)))
            hook('before_commit')
        hook('after_commit')
        return result

    def stage(self,seq,decision):
        """Persist a validated command + next memory/RNG, without advancing state."""
        if type(seq)!=int or seq<1: raise ValueError('sequence')
        decision=json_memory(decision)
        if set(decision)!={'operation_id','command','memory_next','rng_next'}:
            raise ValueError('decision_fields')
        if not isinstance(decision['operation_id'],str) or not decision['operation_id']:
            raise ValueError('operation_id')
        decision['command']=command(decision['command'],self.e.spec)
        body=encode(decision)
        old=self.db.execute('SELECT body FROM m3_decisions WHERE seq=?',(seq,)).fetchone()
        if old:
            if old[0]!=body: raise ValueError('decision_mismatch')
            return
        last=self.db.execute('SELECT coalesce(max(seq),0) FROM m3_checkpoints').fetchone()[0]
        if seq!=last+1 or self.db.execute("SELECT 1 FROM m3_decisions WHERE state='staged'").fetchone():
            raise Unresolved('pending_or_out_of_order')
        with self.db: self.db.execute('INSERT INTO m3_decisions VALUES (?,?,?)',(seq,body,'staged'))

    def advance_short(self,seq,op_id):
        """Only durable operation receipts can authorize checkpoint promotion."""
        row=self.db.execute('SELECT body,state FROM m3_decisions WHERE seq=?',(seq,)).fetchone()
        receipt=self.db.execute('SELECT result,payload FROM m3_receipts WHERE id=?',(op_id,)).fetchone()
        if not row or not receipt: raise Unresolved('missing_decision_or_receipt')
        decision=json.loads(row[0])
        if decision.get('operation_id')!=op_id: raise ValueError('decision_operation_mismatch')
        c=decision['command']
        if c['type'] not in ('STOP','ACTIVATE'): raise ValueError('short_command_required')
        value=c['reason'] if c['type']=='STOP' else c['model']
        if receipt[1]!=encode([c['type'],value]): raise ValueError('receipt_payload_mismatch')
        checkpoint=encode(dict(decision=decision,result=json.loads(receipt[0])))
        existing=self.db.execute('SELECT body FROM m3_checkpoints WHERE seq=?',(seq,)).fetchone()
        if existing and existing[0]!=checkpoint: raise ValueError('checkpoint_mismatch')
        with self.db:
            self.db.execute('INSERT OR IGNORE INTO m3_checkpoints VALUES (?,?)',(seq,checkpoint))
            self.db.execute("UPDATE m3_decisions SET state='committed' WHERE seq=?",(seq,))
