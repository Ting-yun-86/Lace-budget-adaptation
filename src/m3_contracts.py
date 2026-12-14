"""M3 wire contracts. Validation is not a generated-code sandbox."""
import json
import math

VERSION='m3-v1'


def json_memory(value):
    def walk(v,depth):
        if depth>32: raise ValueError('memory_depth')
        if v is None or type(v) in (bool,str): return
        if type(v)==int:
            if abs(v)>2**53-1: raise ValueError('integer_range')
            return
        if type(v)==float:
            if not math.isfinite(v): raise ValueError('nonfinite')
            return
        if type(v)==list:
            for x in v: walk(x,depth+1)
            return
        if type(v)==dict and all(type(k)==str for k in v):
            for x in v.values(): walk(x,depth+1)
            return
        raise ValueError('memory_type')
    walk(value,0)
    body=json.dumps(value,allow_nan=False,sort_keys=True,separators=(',',':'))
    if len(body.encode())>1048576: raise ValueError('memory_size')
    return json.loads(body)


def command(value,spec):
    if type(value)!=dict: raise ValueError('command_type')
    kind=value.get('type')
    if type(kind) is not str: raise ValueError('command_type')
    fields={'EVALUATE':{'type','group','points'},'FIT':{'type','group','snapshot','mode','source'},
            'ACTIVATE':{'type','model'},'STOP':{'type','reason'}}
    if kind not in fields or set(value)!=fields[kind]: raise ValueError('command_fields')
    out=json_memory(value)
    if kind=='EVALUATE':
        if out['group'] not in ('F','M','E'): raise ValueError('group')
        if type(out['points'])!=list or not 1<=len(out['points'])<=64: raise ValueError('batch_size')
        if any(type(p)!=list or any(type(v) not in (int,float) for v in p) for p in out['points']):
            raise ValueError('coordinate_type')
        out['points']=[list(p) for p in spec.normalize(out['points'])]
    elif kind=='FIT':
        if out['group'] not in ('M','E') or out['mode'] not in ('independent','transfer'): raise ValueError('fit_mode')
        if out['mode']=='transfer' and out['group']!='E': raise ValueError('transfer_group')
        if type(out['snapshot'])!=str or not out['snapshot']: raise ValueError('snapshot')
        if out['mode']=='independent' and out['source'] is not None: raise ValueError('source')
        if out['mode']=='transfer' and (type(out['source'])!=str or not out['source']): raise ValueError('source')
    elif kind=='ACTIVATE':
        if type(out['model'])!=str or not out['model']: raise ValueError('model')
    elif out['reason'] not in ('strategy_stop','converged','no_candidates'): raise ValueError('stop_reason')
    return out
