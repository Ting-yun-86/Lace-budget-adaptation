"""Trusted model inference in a disposable process with a hard CPU limit."""
import math
import multiprocessing
import time
from .m1 import Unresolved


def worker(writer,model,points,seconds):
    try:
        import resource
        resource.setrlimit(resource.RLIMIT_CPU,(seconds,seconds))
        from .m2_network import predict
        values=predict(model,points)
        if len(values)!=len(points) or any(not math.isfinite(v) for v in values):
            raise ValueError('prediction_shape_or_finiteness')
        usage=resource.getrusage(resource.RUSAGE_SELF)
        writer.send(dict(values=values,cpu=usage.ru_utime+usage.ru_stime))
    except Exception:
        writer.send(dict(error='trusted_prediction_failure'))
    finally: writer.close()


def predict_bounded(model,points,allowance):
    seconds=math.floor(allowance)
    if seconds<1: raise Unresolved('prediction_cpu_allowance')
    context=multiprocessing.get_context('spawn')
    reader,writer=context.Pipe(duplex=False)
    process=context.Process(target=worker,args=(writer,model,points,seconds),daemon=True)
    try:
        process.start(); writer.close()
        if not reader.poll(seconds+10): raise Unresolved('prediction_watchdog')
        try: result=reader.recv()
        except EOFError: raise Unresolved('prediction_worker_terminated') from None
        if 'error' in result: raise Unresolved('trusted_prediction_failure')
        process.join(timeout=2)
        if process.is_alive() or process.exitcode!=0: raise Unresolved('prediction_exit')
        return result
    finally:
        reader.close(); writer.close()
        if process.pid:
            if process.is_alive(): process.terminate()
            process.join()
