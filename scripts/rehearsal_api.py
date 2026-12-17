"""Private, single-use proposal slots. No implicit retries or submit-on-read."""
from hashlib import sha256
import http.client
import json
import time

from design.rehearsal import compact
from scripts.check_m3_gate1 import write_once
from scripts.engine_audit import require
from scripts.graded_cell import load
from scripts.graded_gpt import MODEL, read_key, transport


def budget(cfg, approval):
    require(approval['scope']=='rehearsal-only-v1.1'
            and approval['verified_by']=='user' and approval['user_confirmed_project_budget'] is True
            and approval['requires_pilot'] is True and approval['formal_sample'] is False
            and approval['project_key_location']=='repository_ignored_local_file'
            and approval['model']==cfg['model']==MODEL
            and approval['max_generation_requests']==cfg['max_generation_requests']==6
            and approval['max_total_usd_micros']==cfg['max_total_usd_micros']==100000
            and approval['automatic_retries']==cfg['automatic_retries']==0, 'project_budget')
    require(cfg['max_body_bytes']==8500 and cfg['max_output_tokens']==1024
            and cfg['reserved_input_tokens']==12000 and cfg['store'] is False
            and cfg['service_tier']=='default' and cfg['reasoning_effort']=='none'
            and cfg['endpoint']=='/v1/responses' and cfg['usd_nano_per_token']==dict(
                input=750, cached=75, output=4500), 'request_bounds')
    rates = cfg['usd_nano_per_token']
    bound = cfg['reserved_input_tokens']*rates['input'] + cfg['max_output_tokens']*rates['output']
    reserve = cfg['reserve_per_request_usd_micros']
    require(bound<=1000*reserve and reserve==16000 and
            reserve*cfg['max_generation_requests']<=cfg['max_total_usd_micros'], 'reserve')
    return reserve


def extract(data, cfg):
    """Charge even a malformed or refused edit. Unknown usage blocks further calls."""
    require(type(data) is dict and data.get('model')==MODEL and data.get('store') is False
            and data.get('service_tier')=='default' and type(data.get('id')) is str
            and bool(data['id']), 'unconfirmed_response')
    u = data.get('usage')
    require(type(u) is dict and all(type(u.get(k)) is int and u[k]>=0 for k in
            ('input_tokens','output_tokens','total_tokens')), 'unconfirmed_usage')
    n, m = u['input_tokens'], u['output_tokens']
    cached = (u.get('input_tokens_details') or {}).get('cached_tokens', 0)
    require(type(cached) is int and 0<=cached<=n<=cfg['reserved_input_tokens']
            and m<=cfg['max_output_tokens'] and n+m==u['total_tokens'], 'token_bounds')
    r = cfg['usd_nano_per_token']
    fee = (n-cached)*r['input']+cached*r['cached']+m*r['output']
    require(fee<=1000*cfg['reserve_per_request_usd_micros'], 'charge')
    usage = dict(input_tokens=n, cached_tokens=cached, output_tokens=m, estimated_usd_nano=fee)
    output = data.get('output')
    if data.get('status')!='completed' or data.get('error') or type(output) is not list:
        return None, usage
    items = [v for v in output if type(v) is not dict or v.get('type')!='reasoning']
    if len(items)!=1 or type(items[0]) is not dict:
        return None, usage
    msg = items[0]
    parts = msg.get('content')
    if (msg.get('type')!='message' or msg.get('role')!='assistant' or
            msg.get('status')!='completed' or type(parts) is not list or len(parts)!=1 or
            type(parts[0]) is not dict or parts[0].get('type')!='output_text' or
            type(parts[0].get('text')) is not str):
        return None, usage
    try:
        return parts[0]['text'].encode('utf-8'), usage
    except UnicodeError:
        return None, usage


def ticket(cfg, slot, release_id, body):
    require(type(slot) is int and 1<=slot<=cfg['max_generation_requests']==6
            and type(body) is bytes and 0<len(body)<=cfg['max_body_bytes'], 'request_slot')
    doc = json.loads(body)
    require(compact(doc)==body and set(doc)=={'model','input','text','store','reasoning',
            'service_tier','max_output_tokens'} and doc['model']==MODEL
            and doc['service_tier']=='default' and doc['store'] is False
            and doc['reasoning']==dict(effort='none') and doc['max_output_tokens']==1024
            and doc['text']['format']['strict'] is True, 'request_policy')
    return dict(slot=slot, model=MODEL, release_sha256=release_id,
                request_sha256=sha256(body).hexdigest(),
                reserved_usd_micros=cfg['reserve_per_request_usd_micros'])


def submit(folder, reservation, body, *, send=transport, credentials=read_key):
    """Only the trusted launcher supplies a body. No credentials reach an evaluator."""
    require(folder.name=='call-%02d'%reservation['slot'] and not folder.exists()
            and folder.resolve()==folder and reservation['request_sha256']==sha256(body).hexdigest(),
            'slot_already_used_or_changed')
    key = credentials()
    folder.mkdir(exist_ok=False)
    write_once(folder/'reserved.json', reservation)
    started = time.monotonic()
    try:
        status, data = send(key, body)
    except (OSError, http.client.HTTPException, ValueError):
        write_once(folder/'unresolved.json', dict(reason='transport', automatic_retries=0))
        raise ValueError('unconfirmed_call_no_retry') from None
    elapsed = time.monotonic()-started
    if status!=200 or type(data) is not dict:
        write_once(folder/'unresolved.json', dict(http=status, automatic_retries=0))
        raise ValueError('http_call_stopped_no_retry')
    write_once(folder/'response.json', data)
    write_once(folder/'seal.json', dict(**reservation, elapsed_s=elapsed,
                                        response_sha256=sha256(compact(data)).hexdigest()))


def read_slot(folder, reservation, cfg):
    require(folder.resolve()==folder and (folder/'seal.json').is_file()
            and not (folder/'unresolved.json').exists(), 'unconfirmed_call_no_retry')
    data = load(folder/'response.json')
    seal = load(folder/'seal.json')
    elapsed = seal['elapsed_s']
    require(type(elapsed) in (int, float) and 0<=elapsed<1e6
            and load(folder/'reserved.json')==reservation and seal==dict(
                **reservation, elapsed_s=elapsed, response_sha256=sha256(compact(data)).hexdigest()),
            'changed_response')
    payload, cost = extract(data, cfg)
    return payload, cost|dict(elapsed_s=elapsed), data['id'], seal
