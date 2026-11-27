#!/usr/bin/env python3
"""Exercise overlapping readiness and cleanup after real child startup failures."""
import os
from pathlib import Path
import sys
import tempfile
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from run import Worker

with tempfile.TemporaryDirectory() as directory:
    root=Path(directory);marker=root/'second-started'
    # The first child cannot become ready until the second child has started.
    # Sequential readiness would time out; this tests actual process lifetimes.
    first_code='import pathlib,time; p=pathlib.Path('+repr(str(marker))+');\nwhile not p.exists(): time.sleep(.01)\nprint(\'{"ready":true}\',flush=True); input()'
    second_code='import pathlib; pathlib.Path('+repr(str(marker))+').touch(); print(\'{"ready":true}\',flush=True); input()'
    workers=[]
    try:
        for i,code in enumerate((first_code,second_code)):
            workers.append(Worker([sys.executable,'-c',code],root/f'{i}.log',timeout=3,wait_ready=False))
        for worker in workers:worker.wait_ready()
        assert all(w.ready['ready'] for w in workers)
        failed=Worker([sys.executable,'-c','raise SystemExit(7)'],root/'failed.log',timeout=3,wait_ready=False)
        workers.append(failed)
        try: failed.wait_ready()
        except RuntimeError:pass
        else:raise AssertionError('failed startup accepted')
    finally:
        for worker in reversed(workers):worker.close()
    assert all(w.p.poll() is not None for w in workers)
    for worker in workers:worker.close() # A failed readiness may already have closed it.
print('PASS: readiness overlaps; failed child rejected; all subprocesses reaped; close is idempotent')
