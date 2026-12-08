"""CPU-only deterministic neural worker; no access to evaluation services."""
import copy
import time


def network(dimension):
    import torch
    layers=[]
    for a,b in zip((dimension,64,64,64),(64,64,64,64)):
        layers.extend((torch.nn.Linear(a,b),torch.nn.ReLU()))
    layers.append(torch.nn.Linear(64,1))
    return torch.nn.Sequential(*layers)


def restore(artifact):
    import torch
    # Construction must not advance the caller's search RNG.
    with torch.random.fork_rng(devices=[]):
        model=network(artifact['dimension'])
    model.load_state_dict({k:torch.tensor(v) for k,v in artifact['weights'].items()})
    model.eval()
    return model


def predict(artifact,points):
    if artifact['kind']=='constant': return [artifact['constant']]*len(points)
    import torch
    with torch.no_grad():
        values=restore(artifact)(torch.tensor(points,dtype=torch.float32)*2-1).flatten()
        values=values*artifact['scale']+artifact['mean']
    return values.tolist()


def train_worker(connection,job):
    """Fresh spawned process; parent enforces wall-clock deadlines."""
    try:
        import torch
        torch.set_num_threads(1)
        torch.use_deterministic_algorithms(True)
        torch.manual_seed(job['seed'])
        start=time.perf_counter()
        model=network(job['dimension'])
        for layer in model:
            if isinstance(layer,torch.nn.Linear):
                torch.nn.init.xavier_uniform_(layer.weight)
                torch.nn.init.zeros_(layer.bias)
        source=job.get('source')
        auxiliary=None
        if source:
            old=restore(source)
            for index in (0,2,4): model[index]=copy.deepcopy(old[index])
            for index in (0,2):
                for param in model[index].parameters(): param.requires_grad_(False)
            auxiliary=torch.nn.Sequential(copy.deepcopy(old[6]),torch.nn.ReLU(),copy.deepcopy(old[8]))
        parameters=list(model.parameters())+(list(auxiliary.parameters()) if auxiliary else [])
        optimizer=torch.optim.Adam([p for p in parameters if p.requires_grad],lr=1e-3)
        x=torch.tensor(job['x'],dtype=torch.float32)*2-1
        y=(torch.tensor(job['y'],dtype=torch.float32).reshape(-1,1)-job['mean'])/job['scale']
        if source:
            mx=torch.tensor(job['mx'],dtype=torch.float32)*2-1
            my=(torch.tensor(job['my'],dtype=torch.float32).reshape(-1,1)-source['mean'])/source['scale']
        for step in range(100):
            optimizer.zero_grad()
            loss=torch.nn.functional.l1_loss(model(x),y)
            if source:
                # Separate observed sets implement the two masks without imputation.
                hidden=model[:6](mx)
                loss=.5*loss+.5*torch.nn.functional.l1_loss(auxiliary(hidden),my)
            if not torch.isfinite(loss): raise ValueError('nonfinite training loss')
            loss.backward(); optimizer.step()
        if any(not torch.isfinite(p).all() for p in parameters): raise ValueError('nonfinite weights')
        connection.send(dict(weights={k:v.detach().tolist() for k,v in model.state_dict().items()},
                             auxiliary_weights={k:v.detach().tolist() for k,v in auxiliary.state_dict().items()} if auxiliary else None,
                             steps=100,worker_seconds=time.perf_counter()-start,torch_version=torch.__version__))
    except Exception as exc:
        connection.send(dict(error=type(exc).__name__+': '+str(exc)))
    finally: connection.close()
