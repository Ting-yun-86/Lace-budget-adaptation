"""Predeclared hand-written Gate 1 controller; no optimization or LLM."""
class Controller:
    def initialize(self, spec, observations, budget, rng):
        return {'step':0,'models':{}}

    def step(self, spec, observations, budget, memory, tools, rng):
        n=memory['step']; models=dict(memory['models']); previous=observations['previous']
        if previous and previous.get('model'):
            models['M' if n==1 else 'E']=previous['model']
        if n in (0,2,4):
            group='M' if n==0 else 'E'; mode='transfer' if n==4 else 'independent'
            cmd=dict(type='FIT',group=group,snapshot=observations['snapshot'],mode=mode,
                     source=models['M'] if n==4 else None)
        elif n in (1,3,5): cmd=dict(type='ACTIVATE',model=models['M' if n==1 else 'E'])
        elif n==6:
            points=[[rng.random() for _ in range(spec['dimension'])] for _ in range(2)]
            values=tools.predict(models['E'],points)
            memory=dict(memory,points=points,prediction=values)
            cmd=dict(type='EVALUATE',group='F',points=points)
        elif n in (7,8): cmd=dict(type='EVALUATE',group='M' if n==7 else 'E',points=memory['points'])
        else: cmd=dict(type='STOP',reason='strategy_stop')
        return cmd,dict(memory,step=n+1,models=models)

    def finalize(self, observations, memory):
        return [p['point_id'] for p in observations]
