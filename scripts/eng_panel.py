"""The 24 engineering-only integration tasks, independent of the PIL solver."""
import csv
from itertools import product
import json
from pathlib import Path
import time

from design.graded_sampling import initial_points, stream_seed
from scripts.check_m3_gate1 import write_once
from scripts.engine_audit import certified_summary, file_digest, require, status_snapshot
from src.m1 import Benchmark, Executor, fingerprint
from src.m2 import Surrogates
from src.m3_isolated import IsolatedPolicy
from src.m3_metrics import feedback
from src.m3_runner import Runner

ROOT = Path(__file__).resolve().parents[1]
PLAN = ROOT/'docs/experiments/graded-evaluation-v1'
CONTROLLER = ROOT/'configs/m3/engineering_controller.py'
CAPS = (150, 300, 600)


def matrix():
    with (PLAN/'run_matrix.csv').open(encoding='utf-8-sig',newline='') as f:
        rows = [r for r in csv.DictReader(f) if r['phase']=='ENG']
    tasks = {}
    expected = list(product(('MW7','LIRCMOP1'),(101,202),CAPS,('A0','A1')))
    for i, (row, (problem,seed,cap,access)) in enumerate(zip(rows,expected,strict=True),1):
        name = 'ENG-%02d' % i
        require((row['task_id'],row['problem'],int(row['seed']),row['access'])==
                (name,problem,seed,access), 'task_id')
        budgets = {g:int(row[g+'_cap']) for g in 'FME'}
        require(budgets==dict(F=3600,M=cap*5,E=cap) and int(row['C_cap'])==cap*2
                and row['group']==row['M_rule']==row['E_rule']=='manual'
                and row['generation_calls']==row['formal_sample']=='0', 'task_scope')
        tasks[name] = dict(task_id=name,problem=problem,seed=seed,access=access,budgets=budgets)
    return tasks


def expectation(task):
    b = task['budgets']
    clipped = task['access']=='A0' and b['E'] < 600
    rounds = {150:3,300:5}[b['E']] if clipped else 10
    counts = dict(F=20+358*rounds,M=b['M'],E=20+58*(rounds-1)) if clipped else b
    return dict(rounds=rounds, clipped=clipped, counts=counts, fits=2*(1+(rounds>=5)+(rounds>=9)),
                calls=2*rounds-int(clipped))


def audit_actions(runner, policy, task, report):
    db = runner.db
    expected = expectation(task)
    cp = runner.get('checkpoint')
    require(cp['state']=='SEALED_COMPLETED' and cp['seq']<=20000, 'unsealed')
    require(report['logical']==expected['counts'] and report['fits']==expected['fits'], 'schedule')
    require(runner.s.audit()['evaluation']=='consistent','ledger')
    seq_hashes = []
    raw, cut = [], None
    queries = list(db.execute("SELECT seq,n,payload,result,state FROM m3_predictions ORDER BY seq,n"))
    require(len(queries)==expected['calls'] and all(q[1]==1 and q[-1]=='committed'
            and len(json.loads(q[2])[1])==len(json.loads(q[3])) for q in queries), 'prediction_calls')
    query_hash = {seq:fingerprint([p,res]) for seq,n,p,res,s in queries}
    chain = 'start'
    for seq, body, receipt, sha in db.execute(
            'SELECT p.seq,p.body,p.receipt,i.sha FROM m3_pending p '
            'JOIN m3_decision_integrity i ON p.seq=i.seq ORDER BY p.seq'):
        action = json.loads(body)
        rec = json.loads(receipt)
        cmd = action['command']
        require(seq==len(seq_hashes)+1==action['seq'] and fingerprint(action)==sha and
                fingerprint(cmd)==action['payload_hash'], 'decision_mismatch')
        chain = fingerprint([chain, sha, query_hash.get(seq)])
        seq_hashes.append(chain)
        if cmd['type']=='EVALUATE':
            n = rec['executed_count']
            require(rec['terminal'] is (n<len(cmd['points'])) and rec['group']==cmd['group'],
                    'prefix_receipt')
            if rec['terminal']:
                require(cut is None and seq==cp['seq'], 'premature_crop')
                cut = dict(seq=seq, group=cmd['group'], requested=len(cmd['points']), executed=n)
        raw.append(dict(seq=seq,raw=cmd,receipt=rec))
    require(len(seq_hashes)==cp['seq'] and (cut is not None)==expected['clipped'], 'terminal_mismatch')
    if cut:
        require(cut['group']=='M' and cut['executed'] in (6,32), 'unexpected_crop')
    else:
        require(raw[-1]['raw']=={'type':'STOP','reason':'strategy_stop'}, 'missing_stop')
    compute = list(db.execute('SELECT kind,actual,state FROM m3_compute'))
    require(all(state=='completed' and cpu is not None for _,cpu,state in compute),'pending_compute')
    cpu = {kind:sum(n for k,n,_ in compute if k==kind) for kind in ('prediction','policy')}
    require(cpu['policy']<=300 and cpu['prediction']<=120, 'cpu')
    require(len(policy.transport)==cp['seq']+2 and
            sum(row['predictions'] for row in policy.transport)==expected['calls'], 'transport')
    report.update(operations=cp['seq'], action_sha256=chain, clip=cut, cpu_s=cpu,
                  calls=expected['calls'], requested_bytes=sum(z['request_bytes'] for z in policy.transport),
                  command_sha256=fingerprint(raw), checkpoint_sha256=fingerprint(cp))
    return dict(prefixes=seq_hashes, data=raw, transport=policy.transport)


def run_cell(folder, release, task):
    start = time.monotonic()
    folder.mkdir(exist_ok=False)
    write_once(folder/'ticket.json', dict(release=release, task=task))
    seed = task['seed']
    points = initial_points(seed)
    report = dict(**task, source_sha=release['source_sha'], release_sha256=fingerprint(release),
                  initial_design=fingerprint(points), generation_requests=0, formal_sample=False)
    policy = IsolatedPolicy(CONTROLLER.read_text(encoding='utf8'))
    e = Executor(folder, Benchmark(task['problem']), task['budgets'])
    try:
        models = Surrogates(e,stream_seed(seed,'training'))
        e.initialize(points)
        runner = Runner(e,models,dict(role='engineering',release=release,task=task),
                        seed,aware=task['access']=='A1')
        outcome = runner.run(policy)
        if outcome['status']!='completed':
            event=e.db.execute("SELECT body FROM events WHERE kind='m3_fault' ORDER BY id DESC LIMIT 1").fetchone()
            reason=json.loads(event[0]).get('reason') if event else None
            safe={'isolated_startup_watchdog','isolated_request_watchdog',
                  'isolated_prediction_reply_watchdog','isolated_response_watchdog',
                  'isolated_startup_attestation','isolated_startup_closed'}
            diagnostic=dict(task_id=task['task_id'],committed=runner.get('checkpoint')['seq'],
                            reason=reason if reason in safe else 'review_private_ledger',
                            ticks=e.accounting()['ticks'])
            print('LACE_ENG_PAUSE '+json.dumps(diagnostic),flush=True)
        require(outcome['status']=='completed', 'nonterminal_engineering_cell')
        report.update(certified_summary(e,models,outcome,expectation(task)['fits']))
        actions = audit_actions(runner,policy,task,report)
        require(feedback(e,models,'F0')==dict(final_hv=report['raw_hv']), 'feedback')
        write_once(folder/'commands.json',actions)
    except Exception as exc:
        report.update(status='unresolved',replay_verified=False,exception=type(exc).__name__,
                      pending=status_snapshot(e))
        write_once(folder/'unresolved.json',report)
        raise
    finally:
        e.close()
    report.update(ledger_sha256=file_digest(folder/'ledger.sqlite'),
                  actions_sha256=file_digest(folder/'commands.json'),elapsed_s=time.monotonic()-start)
    write_once(folder/'public.json',report)
    return report


def verify_group(rows, prefixes):
    require(len(rows)==6 and len({(r['problem'],r['seed'],r['initial_design']) for r in rows})==1,
            'unpaired_initialization')
    blind = sorted([r for r in rows if r['access']=='A0'],key=lambda r:r['budgets']['E'])
    require(len(blind)==3 and [r['budgets']['E'] for r in blind]==list(CAPS),'missing_blind')
    longest = prefixes[blind[-1]['task_id']]
    for r in blind:
        seq = prefixes[r['task_id']]
        require(len(seq)==r['operations'] and seq==longest[:len(seq)] and seq[-1]==r['action_sha256'],
                'a0_actual_command_or_rng_mismatch')
    return [len(prefixes[r['task_id']]) for r in blind]
