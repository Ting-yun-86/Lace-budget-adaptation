"""Trusted SDK adapter. Never hand this Python object to untrusted code."""
import random
from .m3_compute import Compute
from .m1 import encode, fingerprint
from .m3_contracts import json_memory


def seed_for(seed, stream):
    return int(fingerprint(['m3-rng-v1', seed, stream])[:12], 16)


def restore_rng(state):
    rng = random.Random()
    def tuples(x):
        return tuple(tuples(v) for v in x) if isinstance(x, list) else x
    rng.setstate(tuples(state))
    return rng


def initial_rng(seed):
    return json_memory(list_state(random.Random(seed_for(seed, 'policy')).getstate()))


def list_state(x):
    return [list_state(v) for v in x] if isinstance(x, tuple) else x


class SDK:
    def __init__(self, service, views, decision):
        self.s, self.v, self.seq = service, views, decision
        self.db = service.db
        self.calls = 0
        self.db.execute('CREATE TABLE IF NOT EXISTS m3_predictions(seq INTEGER,n INTEGER,payload TEXT,result TEXT,state TEXT,PRIMARY KEY(seq,n))')
        self.db.commit()

    def predict(self, model, points):
        self.calls += 1
        if self.calls > 32 or not 1 <= len(points) <= 1024:
            raise ValueError('prediction_resource_limit')
        raw = self.v.resolve('model', model)
        points = [list(x) for x in self.s.e.spec.normalize(points)]
        payload = encode([model, points])
        old = self.db.execute('SELECT payload,result,state FROM m3_predictions WHERE seq=? AND n=?', (self.seq, self.calls)).fetchone()
        if old:
            if old[0] != payload: raise ValueError('prediction_replay_mismatch')
            if old[2] != 'committed':
                from .m1 import Unresolved
                raise Unresolved('prediction_outcome_unknown')
            import json
            return json.loads(old[1])
        import json
        count = sum(len(json.loads(p)[1]) for (p,) in self.db.execute('SELECT payload FROM m3_predictions'))
        if count + len(points) > 1000000: raise ValueError('prediction_resource_limit')
        with self.db:
            self.db.execute('INSERT INTO m3_predictions VALUES (?,?,?,NULL,?)', (self.seq,self.calls,payload,'reserved'))
        compute=Compute(self.db)
        ticket=compute.begin('prediction',f'{self.seq}:{self.calls}')
        from .m3_prediction import predict_bounded
        receipt=predict_bounded(self.s.model(raw),points,ticket[2])
        result=receipt['values']
        compute.finish(ticket,receipt['cpu'])
        with self.db:
            self.db.execute("UPDATE m3_predictions SET result=?,state='committed' WHERE seq=? AND n=?", (encode(result),self.seq,self.calls))
        return result
