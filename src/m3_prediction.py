"""Trusted model inference in a disposable process with a hard CPU limit."""
import math
import multiprocessing
import os
import time
from .m1 import Unresolved


def _windows_process_limit(seconds):
    """Limit this disposable worker only. Refuse inference if assignment fails.

    JOB_OBJECT_LIMIT_PROCESS_TIME caps user CPU. The receipt also counts kernel
    CPU, and the parent still enforces a wall deadline. This is not Gate 2.
    """
    import ctypes as ct
    from ctypes.wintypes import BOOL, DWORD, HANDLE, LPCWSTR, LPVOID

    class BasicLimits(ct.Structure):
        # JOBOBJECT_BASIC_LIMIT_INFORMATION, including pointer-size alignment.
        _fields_ = [('process_time', ct.c_int64), ('job_time', ct.c_int64),
                    ('flags', DWORD), ('min_ws', ct.c_size_t), ('max_ws', ct.c_size_t),
                    ('process_count', DWORD), ('affinity', ct.c_size_t),
                    ('priority', DWORD), ('scheduling', DWORD)]

    kernel = ct.WinDLL('kernel32', use_last_error=True)
    kernel.CreateJobObjectW.argtypes = (LPVOID, LPCWSTR)
    kernel.CreateJobObjectW.restype = HANDLE
    kernel.SetInformationJobObject.argtypes = (HANDLE, ct.c_int, LPVOID, DWORD)
    kernel.SetInformationJobObject.restype = BOOL
    kernel.AssignProcessToJobObject.argtypes = (HANDLE, HANDLE)
    kernel.AssignProcessToJobObject.restype = BOOL
    kernel.GetCurrentProcess.argtypes = ()
    kernel.GetCurrentProcess.restype = HANDLE
    kernel.CloseHandle.argtypes = (HANDLE,)
    kernel.CloseHandle.restype = BOOL
    job = kernel.CreateJobObjectW(None, None)
    if not job:
        raise ct.WinError(ct.get_last_error())
    try:
        limits = BasicLimits(process_time=seconds * 10_000_000, flags=0x2)
        if not kernel.SetInformationJobObject(job, 2, ct.byref(limits), ct.sizeof(limits)):
            raise ct.WinError(ct.get_last_error())
        if not kernel.AssignProcessToJobObject(job, kernel.GetCurrentProcess()):
            raise ct.WinError(ct.get_last_error())
    finally:
        # Assigned processes retain their job until exit. No kill-on-close flag.
        kernel.CloseHandle(job)


def worker(writer,model,points,seconds):
    try:
        if os.name == 'nt':
            _windows_process_limit(seconds)
        else:
            import resource
            resource.setrlimit(resource.RLIMIT_CPU,(seconds,seconds))
        from .m2_network import predict
        values=predict(model,points)
        if len(values)!=len(points) or any(not math.isfinite(v) for v in values):
            raise ValueError('prediction_shape_or_finiteness')
        cpu = time.process_time()
        if cpu > seconds:
            raise ValueError('prediction_cpu_exceeded')
        writer.send(dict(values=values,cpu=cpu))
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
