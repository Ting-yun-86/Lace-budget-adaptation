"""Exact 2-D minimization HV; no automatic reference selection or normalization."""
import math


def hypervolume(points,reference):
    def pair(p):
        if len(p)!=2 or any(type(v) not in (int,float) or not math.isfinite(v) for v in p):
            raise ValueError('finite_2d_required')
        return tuple(p)
    rx,ry=pair(reference)
    points=sorted(set(pair(p) for p in points))
    height=ry; area=0.
    for x,y in points:
        if x<rx and y<height:
            area+=(rx-x)*(height-y); height=y
    return area


def certified_hv(executor,reference):
    executor.audit()
    return hypervolume([p['F'] for p in executor.archive()],reference)
