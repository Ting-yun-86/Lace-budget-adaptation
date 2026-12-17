"""One conditional, non-confirmatory design block. CPU stages have no submit path.

--issue binds the successful pilot, environment, implementation and approval.
--advance stops at the next missing generation. Only --propose N can submit
the two slots of generation N. --audit replays everything without a network.
"""
import argparse
from concurrent.futures import ProcessPoolExecutor
from hashlib import sha256
import json
from multiprocessing import get_context
from pathlib import Path
import subprocess

from design import proposal_space as space, rehearsal as design
from design.graded_bridge import rule_id
from design.graded_controller import GradedController
from design.pilot_gate import evaluate_rehearsal
from scripts import graded_panel as pilot, rehearsal_api as api
from scripts.check_m3_gate1 import clean_revision, write_once
from scripts.eng_panel import ROOT
from scripts.engine_audit import file_digest, require
from scripts.graded_cell import BUDGETS, host_stamp, load, read_cell, run_cell
from src.m1 import fingerprint

CFG = ROOT/'configs/graded/rehearsal-v1.json'
HOME = pilot.PANEL.parent/'RHS-v1.1-20261216'
APPROVAL = pilot.PANEL.parent/'project-approval.json'
PUBLIC = ROOT/'registry/graded/pilot-v1.1/summary.json'
STARTS = {rule_id(x): x for x in space.SEEDS}
LABELS = dict(development='D', mock_validation='V', mock_test='T')


def checks(cfg, protocol, approval):
    p = protocol['rehearsal']
    require(cfg['id']==HOME.name and cfg['role']=='technical_rehearsal'
            and cfg['require_pilot']==pilot.PANEL.name
            and cfg['protocol_sha256']==file_digest(pilot.PROTOCOL)
            and cfg['roles']==list(design.ROLES) and cfg['arms']==list(design.ARMS)
            and cfg['local_cpu_only'] is True and cfg['max_parallel']==3
            and all(cfg[k] is False for k in ('formal_test_released','formal_sample',
                                               'enable_reuse','enable_replacement'))
            and cfg['max_solves']==p['max_solves']==88 and cfg['max_C']==p['C_max_total']==52800
            and cfg['mutation_master_seed']==16122026 and cfg['mutation_rng']=='random.Random.PerSlot'
            and p['problems']==['MW7','LIRCMOP1'] and p['enable_pressure_both_arms'] is True
            and p['formal_sample'] is False and p['max_generation_requests']==6
            and len({s for k in design.ROLES.values() for s in p[k]})==6
            and all(len(design.grid(protocol, role))==4 for role in design.ROLES), 'scope')
    require(cfg['score']==dict(transform='identity', reference=[2,2], scale=4, empty=0,
            Q=None, aggregation='mean_of_four', tie_break=['branches_asc','sha256_asc']),
            'scoring')
    return api.budget(cfg, approval)


def bind_pilot(cfg, protocol):
    pilot_cfg, frozen = pilot.inputs()
    require(frozen==protocol and (pilot.PANEL/'decision.json').is_file(), 'pilot_incomplete')
    verdict, _, _ = pilot.certified_panel(pilot_cfg, pilot.pilot_matrix(frozen), frozen, deep=False)
    require(verdict['completed']==32 and verdict['unresolved']==0 and verdict['generation_requests']==0
            and verdict['source_sha']==cfg['require_pilot_sha']
            and verdict['verdict']['passed'] is True and load(PUBLIC)['decision']==verdict,
            'pilot_gate_not_passed')
    return fingerprint(verdict)


def release_data(source, cfg, protocol):
    approval = load(APPROVAL)
    checks(cfg, protocol, approval)
    files = (Path(__file__), ROOT/'design/rehearsal.py', ROOT/'scripts/rehearsal_api.py',
             ROOT/'scripts/graded_gpt.py', ROOT/'scripts/graded_panel.py',
             ROOT/'scripts/check_m3_gate1.py', ROOT/'scripts/eng_panel.py')
    return dict(id=cfg['id'], source_sha=source, host=host_stamp(), roles=cfg['roles'],
                config_sha256=file_digest(CFG), approval_sha256=fingerprint(approval),
                protocol_sha256=cfg['protocol_sha256'], pilot_sha256=bind_pilot(cfg, protocol),
                launchers={p.relative_to(ROOT).as_posix():file_digest(p) for p in files},
                prompt_sha256=sha256(design.PROMPT.encode('ascii')).hexdigest(),
                schema_sha256=fingerprint(design.schema()), starts=list(STARTS),
                score=cfg['score'], formal_sample=False, formal_test_released=False)


def clean(source):
    require(clean_revision(ROOT)==source and subprocess.check_output(
            ['git','rev-parse','@{u}'], cwd=ROOT, text=True).strip()==source, 'unpublished_revision')


def issue(cfg, protocol):
    require(HOME.resolve()==HOME and not HOME.exists(), 'existing_release')
    source = clean_revision(ROOT)
    clean(source)
    for path in (HOME/'release.json', ROOT/'.env.local', APPROVAL):
        require(subprocess.run(['git','check-ignore','--quiet','--',path.relative_to(ROOT).as_posix()],
                               cwd=ROOT).returncode==0, 'private_path')
    release = release_data(source, cfg, protocol)
    clean(source)
    HOME.mkdir(exist_ok=False)
    write_once(HOME/'release.json', release)
    print('ISSUED', release['id'], fingerprint(release))


def task_spec(protocol, arm, role, number, index, rule, parent):
    problem, seed = design.grid(protocol, role)[index]
    require(arm in design.ARMS and 1<=number<=8 and (parent is None or role=='development'),
            'task_scope')
    policy = GradedController(protocol, seed, 'frozen', role=role, frozen=space.encode(rule),
                              parent=space.encode(parent) if parent is not None else None)
    key = 'RHS-%s-%s%02d-%d'%(arm[0].upper(), LABELS[role], number, index+1)
    task = dict(task_id=key, role=role, group='frozen', budgets=BUDGETS.copy(),
                controller=policy.source, problem=problem, seed=seed, arm=arm, slot=number,
                rule=rule_id(rule), parent=rule_id(parent) if parent is not None else None)
    return task, policy


def execute(release, task, policy):
    return run_cell(HOME/task['task_id'], release, task, policy)


class AwaitingGeneration(Exception):
    pass


class Block:
    """Reconstruct the sequence from scratch on every invocation, even after a stop."""

    def __init__(self, cfg, protocol, *, advance=False, propose=None, deep=False):
        require(HOME.is_dir() and HOME.resolve()==HOME, 'missing_release')
        release = load(HOME/'release.json')
        self.source = release['source_sha']
        if advance or propose:
            clean(self.source)
            require(not (HOME/'decision.json').exists(), 'already_completed')
        require(release==release_data(self.source,cfg,protocol), 'release_drift')
        self.cfg, self.protocol, self.release = cfg, protocol, release
        self.advance, self.propose, self.deep = advance, propose, deep
        self.rules = {a:dict(STARTS) for a in design.ARMS}
        self.slots = {a:[] for a in design.ARMS}
        self.panels = {a:{r:{} for r in design.ROLES} for a in design.ARMS}
        self.calls, self.receipts, self.summaries = [], [], []
        self.api_ids, self.files = set(), {'release.json', 'run_catalog.sqlite'}
        self.region_counts, self.initial, self.duplicates = {}, {}, {}
        self.submitted = 0

    def checkpoint(self, name, value):
        path = HOME/name
        if not path.exists():
            require(self.advance and not self.deep, 'missing_checkpoint_'+name)
            write_once(path, value)
        require(load(path)==value, 'checkpoint_changed_'+name)
        self.files.add(name)

    def panel(self, entries, role):
        tasks = []
        for arm, number, key, parent in entries:
            rule = self.rules[arm][key]
            other = self.rules[arm][parent] if parent is not None else None
            for i in range(4):
                tasks.append(task_spec(self.protocol, arm, role, number, i, rule, other))
        pending = []
        for task, policy in tasks:
            name = task['task_id']
            require(name not in self.files, 'duplicate_task')
            self.files.add(name)
            if not (HOME/name).exists():
                pending.append((task, policy))
            else:
                require((HOME/name/'seal.json').is_file(), 'unfinished_'+name)
        require(len(tasks)+len(self.receipts)<=self.cfg['max_solves'], 'solve_cap')
        if pending:
            require(self.advance and not self.deep, 'sealed_panel_required')
            width = self.cfg['max_parallel']
            with ProcessPoolExecutor(max_workers=width, mp_context=get_context('spawn')) as pool:
                for offset in range(0, len(pending), width):
                    clean(self.source)
                    batch = pending[offset:offset+width]
                    print('START', *(t['task_id'] for t, _ in batch), flush=True)
                    jobs = [pool.submit(execute, self.release, t, c) for t, c in batch]
                    for job in jobs:
                        print('SEALED', json.dumps(job.result()), flush=True)
        for task, policy in tasks:
            name = task['task_id']
            report, trace, receipt = read_cell(HOME/name, self.release, task, policy, deep=self.deep)
            require(report['generation_requests']==0 and report['fits']==20
                    and report['ticks']<=3000, 'solver_limits')
            design.utility(report)
            ident = (task['problem'], task['seed'])
            stamp = (report['initial_design'], report['initial_hv'], report['training_seed'])
            require(self.initial.setdefault(ident, stamp)==stamp, 'paired_initialization')
            # Check deterministic re-evaluations of common rules without sharing a run.
            signature = [(r['m_ids'], r['e_ids'], r['raw_hv']) for r in trace['rounds']]
            pair = ident+(task['rule'],)
            summary = (fingerprint(signature), report['parameters_sha256'])
            require(self.duplicates.setdefault(pair, summary)==summary, 'paired_rule_drift')
            self.panels[task['arm']][role].setdefault(task['rule'], []).append((report, trace))
            self.receipts.append(receipt)
            self.summaries.append(report)
            if self.deep:
                print('CHECKED', name, flush=True)

    def generation_call(self, generation, slot, body):
        folder = HOME/('call-%02d'%slot)
        reserve = api.ticket(self.cfg, slot, fingerprint(self.release), body)
        require(len(self.calls)+1==slot and
                slot*reserve['reserved_usd_micros']<=self.cfg['max_total_usd_micros'], 'call_cap')
        if not folder.exists():
            if self.advance:
                raise AwaitingGeneration(generation)
            require(self.propose==generation and not self.deep and self.submitted<2,
                    'generation_not_requested')
            clean(self.source)
            require(not (HOME/'finalists.json').exists() and not (HOME/'delivery.json').exists()
                    and not (HOME/'decision.json').exists()
                    and not any('-V' in d.name or '-T' in d.name for d in HOME.iterdir())
                    and {d.name for d in HOME.glob('call-*')}==
                        {'call-%02d'%i for i in range(1,slot)}, 'role_or_slot_order')
            require(load(HOME/'release.json')==self.release
                    and fingerprint(load(APPROVAL))==self.release['approval_sha256'], 'approval_drift')
            api.submit(folder, reserve, body)
            self.submitted += 1
        payload, usage, provider_id, seal = api.read_slot(folder, reserve, self.cfg)
        require(provider_id not in self.api_ids, 'receipt_reused')
        self.api_ids.add(provider_id)
        self.calls.append(dict(slot=slot, usage=usage, seal_sha256=fingerprint(seal)))
        self.files.add(folder.name)
        return payload

    def leaders(self, role):
        return {a:design.ranking(self.rules[a], self.panels[a][role])[:2] for a in design.ARMS}

    def generation(self, gen):
        leaders = self.leaders('development')
        self.checkpoint('parents-%d.json'%gen, dict(parents=leaders,
                        complete_panels=fingerprint(self.receipts)))
        # Both parents and inputs are frozen before reading either child.
        dev = self.panels['gpt']['development']
        bodies = [design.request(self.cfg, self.protocol, self.rules['gpt'][h],
                  dev[h], dev[leaders['gpt'][1-i]], gen) for i,h in enumerate(leaders['gpt'])]
        entries = []
        for arm in design.ARMS:
            for i,h in enumerate(leaders[arm]):
                slot = 2*(gen-1)+i+1
                parent = self.rules[arm][h]
                if arm=='gpt':
                    payload = self.generation_call(gen, slot, bodies[i])
                else:
                    payload = design.mutation(parent, self.cfg['mutation_master_seed'], slot)
                status, rule = design.classify(parent, payload, self.rules[arm])
                self.region_counts[arm,slot] = status.pop('regions')
                self.slots[arm].append(dict(slot=slot, parent=h, probe=None, **status))
                if status['status']=='accepted':
                    self.rules[arm][status['child']] = rule
                    entries.append((arm, slot+2, status['child'], h))
        if self.propose==gen:
            print('GENERATION', gen, json.dumps([dict(slot=c['slot'], **c['usage'])
                  for c in self.calls[-2:]]), 'submitted', self.submitted, flush=True)
            return False
        manifest = {a:[dict(r, regions=self.region_counts[a,r['slot']])
                       for r in self.slots[a][-2:]] for a in design.ARMS}
        self.checkpoint('proposals-%d.json'%gen, dict(arms=manifest, calls=self.calls[-2:]))
        self.panel(entries, 'development')
        for arm, number, key, parent in entries:
            # The first divergent purchase per trajectory is checked on the
            # actual parent prefix, including identical candidate ordinals.
            rows = self.panels[arm]['development']
            child, base = rows[key], rows[parent]
            divergences = []
            for (r, tr), (_, ref) in zip(child, base, strict=True):
                probe = first_change(tr, ref)
                if probe is not None:
                    divergences.append(dict(probe, problem=r['task']['problem'], seed=r['task']['seed']))
            self.slots[arm][number-3]['probe'] = next(iter(divergences), None)
        return True

    def run(self):
        self.panel([(a,n,h,None) for a in design.ARMS for n,h in enumerate(STARTS,1)],
                   'development')
        for gen in range(1,4):
            if not self.generation(gen):
                return
        require(not self.propose, 'invalid_generation')
        finalists = self.leaders('development')
        self.checkpoint('finalists.json', dict(arms=finalists, development=fingerprint(self.receipts)))
        self.panel([(a,n,h,None) for a in design.ARMS for n,h in enumerate(finalists[a],1)],
                   'mock_validation')
        winners = {a:hs[0] for a,hs in self.leaders('mock_validation').items()}
        self.checkpoint('delivery.json', dict(arms=winners, validated=fingerprint(self.receipts)))
        self.panel([(a,1,winners[a],None) for a in design.ARMS], 'mock_test')
        return self.complete(winners)

    def complete(self, winners):
        allowed = self.files|{'decision.json','run_catalog.sqlite-wal','run_catalog.sqlite-shm'}
        require(all(p.name in allowed for p in HOME.iterdir()), 'unaccounted_artifacts')
        n = len(self.receipts)
        n_rules = sum(map(len, self.rules.values()))
        totals = {g:sum(r['logical'][g] for r in self.summaries) for g in 'FME'}
        ticks = sum(r['ticks'] for r in self.summaries)
        charge = sum(c['usage']['estimated_usd_nano'] for c in self.calls)
        require(40<=n==4*n_rules+24<=88 and len(self.initial)==12
                and n==len({r['ledger_sha256'] for r in self.receipts})
                and totals['F']==3600*n and totals['M']==1500*n and totals['E']<=300*n
                and ticks==totals['M']+5*totals['E']<=264000
                and len(self.calls)==len(self.api_ids)==6
                and charge<=1000*self.cfg['max_total_usd_micros'], 'accounting')
        records = [dict(arm=a, status='completed', ledger_verified=True, isolation_verified=True,
                        starts=list(STARTS), delivered=winners[a], slots=self.slots[a])
                   for a in design.ARMS]
        verdict = evaluate_rehearsal(records, self.protocol)
        result = dict(id=self.cfg['id'], formal_sample=False, formal_test_released=False,
                      source_sha=self.source, release_sha256=fingerprint(self.release),
                      receipts_sha256=fingerprint(self.receipts), proposals_sha256=fingerprint(records),
                      calls_sha256=fingerprint(self.calls), completed=n, unresolved=0,
                      counts=totals, ticks=ticks, C=ticks/5, fits=20*n, generation_requests=6,
                      estimated_usd_nano=charge, winners=winners, verdict=verdict)
        path = HOME/'decision.json'
        if path.is_file():
            require(load(path)==result, 'decision_drift')
        elif self.deep:
            write_once(path, result)
        elif not self.advance:
            raise ValueError('deep_audit_required')
        return result


def first_change(trace, parent_trace):
    """Compare purchases up to first split. The replay separately checks pool construction."""
    probe = trace['probe']
    for r, p in zip(trace['rounds'], parent_trace['rounds'], strict=True):
        require(r['t']==p['t'] and r['active']==p['active'] and
                r['wait_before']==p['wait_before'], 'different_prefix')
        for g in ('M','E'):
            field = g.lower()+'_ids'
            if set(r[field])!=set(p[field]):
                require(probe is not None and probe['stage']==g and probe['t']==r['t']
                        and set(probe['parent_ids'])==set(p[field])
                        and set(probe['child_ids'])==set(r[field]), 'unverified_probe')
                return probe
        require(all(r[k]==p[k] for k in ('raw_hv','ticks','hits','m_pass')), 'different_outcomes')
    require(probe is None, 'unreproduced_change')
    return None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    opts = parser.add_mutually_exclusive_group(required=True)
    for name in ('check','issue','advance','audit'):
        opts.add_argument('--'+name, action='store_true')
    opts.add_argument('--propose', type=int, choices=[1,2,3])
    args = parser.parse_args()
    cfg, protocol = load(CFG), load(pilot.PROTOCOL)
    if args.check:
        print('RESERVATION_USD_MICROS', checks(cfg, protocol, load(APPROVAL)))
    elif args.issue:
        issue(cfg, protocol)
    else:
        block = Block(cfg, protocol, advance=args.advance, propose=args.propose, deep=args.audit)
        try:
            report = block.run()
        except AwaitingGeneration as exc:
            print('AWAITING_GENERATION', exc.args[0], flush=True)
        else:
            if report:
                print('AUDITED' if args.audit else 'READY_FOR_AUDIT', json.dumps(report))


if __name__=='__main__':
    main()
