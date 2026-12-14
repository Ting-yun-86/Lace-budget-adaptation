"""Handwritten synthetic check. Never dispatched as an engineering controller."""


def initialize(spec, observations, budget, rng):
    return {'n': 0, 'models': {}, 'chosen': []}


def step(spec, observations, budget, memory, tools, rng):
    n = memory['n']
    next_state = dict(memory, n=n+1)
    if n == 0:
        trial = [[rng.random() for j in range(spec['dimension'])] for i in range(4)]
        k = 2 if budget is None or budget['E']['total'] < 300 else 4
        cmd = dict(type='EVALUATE', group='M', points=trial[:k])
    elif n == 1:
        cmd = dict(type='FIT', group='M', snapshot=observations['snapshot'],
                   mode='independent', source=None)
    elif n == 2:
        handle = observations['previous']['model']
        next_state['models'] = {'M': handle}
        cmd = dict(type='ACTIVATE', model=handle)
    elif n == 3:
        trial = [[rng.random() for j in range(spec['dimension'])] for i in range(8)]
        y = tools.predict(memory['models']['M'], trial)
        selected = [trial[i] for i in sorted(range(8), key=lambda i:(y[i],i))[:2]]
        next_state['chosen'] = selected
        next_state['forecast'] = y
        cmd = dict(type='EVALUATE', group='F', points=selected)
    elif n == 4 or n == 5:
        cmd = dict(type='EVALUATE', group='M' if n == 4 else 'E', points=memory['chosen'])
    elif n < 9 and budget is None:
        # Exactly two 53-item batches before the first unequal E prefix.
        trial = [[rng.random() for j in range(spec['dimension'])] for i in range(53)]
        cmd = dict(type='EVALUATE', group='E', points=trial)
    else:
        cmd = dict(type='STOP', reason='strategy_stop')
    return cmd, next_state


def finalize(observations, memory):
    return []
