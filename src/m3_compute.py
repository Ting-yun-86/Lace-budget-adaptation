"""Durable compute reservations. OS enforcement is a separate required layer."""
import time
from .m1 import Unresolved

class Compute:
    LIMITS={'policy':(2.,300.),'prediction':(120.,120.)}
    def __init__(self,db):
        self.db=db
        db.execute('CREATE TABLE IF NOT EXISTS m3_compute(id INTEGER PRIMARY KEY,kind TEXT,operation TEXT,reserved REAL,actual REAL,state TEXT)')
        db.commit()

    def begin(self,kind,operation):
        per,total=self.LIMITS[kind]
        used=self.db.execute('SELECT coalesce(sum(coalesce(actual,reserved)),0) FROM m3_compute WHERE kind=?',(kind,)).fetchone()[0]
        if used>=total: raise Unresolved('compute_limit')
        allowance=min(per,total-used)
        with self.db:
            ident=self.db.execute('INSERT INTO m3_compute(kind,operation,reserved,state) VALUES (?,?,?,?)',
                (kind,operation,allowance,'reserved')).lastrowid
        return ident,time.process_time(),allowance

    def finish(self,ticket,actual=None):
        ident,started,allowance=ticket
        elapsed=time.process_time()-started if actual is None else actual
        import math
        if type(elapsed) not in (int,float) or not math.isfinite(elapsed) or elapsed<0: raise ValueError("compute_receipt")
        with self.db:
            self.db.execute("UPDATE m3_compute SET actual=?,state='completed' WHERE id=? AND state='reserved'",(elapsed,ident))
        if elapsed>allowance: raise Unresolved('compute_limit_requires_classification')

    def snapshot(self):
        return [list(row) for row in self.db.execute('SELECT * FROM m3_compute ORDER BY id')]
