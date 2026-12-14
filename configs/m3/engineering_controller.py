"""Fixed, non-LLM integration controller for the 24 ENG cells only.

A0 sends the same raw action prefix until the host clips a purchase. A1
uses the same ten rounds and divides the remaining M/E allowances equally.
The sole purpose is to exercise the engine through real budget boundaries.
"""


def initialize(spec, observations, budget, rng):
    return dict(t=1, phase='fit_M', active={}, cursor=0, x=[], m=[], e=[])


def buy(group, xs, memory, next_phase):
    start = memory['cursor']
    batch = xs[start:start+64]
    end = start + len(batch)
    out = dict(memory, cursor=end)
    if end == len(xs):
        out.update(phase=next_phase, cursor=0)
    return dict(type='EVALUATE', group=group, points=batch), out


def step(spec, observations, budget, memory, tools, rng):
    old = observations['previous']
    state = dict(memory)
    t = state['t']
    if state['phase'] == 'end':
        t = t+1
        if t > 10:
            return dict(type='STOP', reason='strategy_stop'), state
        state.update(t=t, phase='fit_M' if t in (5, 9) else 'new', x=[], m=[], e=[])
    phase = state['phase']
    if phase in ('fit_M', 'fit_E'):
        group = 'M' if phase == 'fit_M' else 'E'
        cmd = dict(type='FIT', group=group, mode='independent',
                   source=None, snapshot=observations['snapshot'])
        return cmd, dict(state, phase='activate_'+group)
    if phase in ('activate_M', 'activate_E'):
        group = 'M' if phase == 'activate_M' else 'E'
        active = dict(state['active'])
        active[group] = old['model']
        return dict(type='ACTIVATE', model=active[group]), dict(
            state, active=active, phase='fit_E' if group=='M' else 'new')
    if phase == 'new':
        # Keep random numbers and candidate order independent of budget.
        state['x'] = [[rng.random() for j in range(spec['dimension'])] for i in range(358)]
        phase = state['phase'] = 'f'
    if phase == 'f':
        return buy('F', state['x'], state, 'pick_M')
    if phase == 'pick_M':
        n = 298 if budget is None else budget['M']['remaining']//(11-t)
        x = state['x']
        forecast = tools.predict(state['active']['M'],x)
        values = {tuple(row['x']):row['values']['F'] for row in observations['points']}
        order = sorted(range(len(x)),key=lambda i:(forecast[i],sum(values[tuple(x[i])]),i))
        state['m'] = [x[i] for i in order[:n]]
        phase = state['phase'] = 'm'
    if phase == 'm':
        return buy('M', state['m'], state, 'pick_E')
    if phase == 'pick_E':
        n = 58 if budget is None else budget['E']['remaining']//(11-t)
        x = state['m']
        forecast = tools.predict(state['active']['E'],x)
        measured = {tuple(row['x']):row['values']['M'][0] for row in observations['points']
                    if row['mask']['M']}
        # ENG exercises even an empty feasible pool. Prioritize passers,
        # then the least violating M labels. PIL has stricter eligibility.
        order = sorted(range(len(x)),key=lambda i:(
            max(0,measured[tuple(x[i])]),forecast[i],i))
        state['e'] = [x[i] for i in order[:n]]
        phase = state['phase'] = 'e'
    if phase == 'e':
        return buy('E', state['e'], state, 'end')
    return {}, state


def finalize(observations, memory):
    return []
