#!/usr/bin/env python3
"""One short, allocated Slurm job: correctness and paired 1/2-GPU experiments."""
import csv
import json
import os
from pathlib import Path
import statistics
import subprocess
import sys
import time

if os.environ.get('SLURM_JOB_PARTITION') != 'dev' or not os.environ.get('SLURM_JOB_ID'):
    raise SystemExit('Run only inside a dev Slurm allocation.')
job = os.environ['SLURM_JOB_ID']
result = Path('results/pipeline') / f'nano5-{job}'
result.mkdir(parents=True, exist_ok=False)
start = time.monotonic()
# Stop launching measurements before the allocation timeout. Slurm caps all processes at 110 s.
deadline = start + 100

def execute(command, log, limit=30):
    remaining = deadline-time.monotonic()
    if remaining < 2:
        raise TimeoutError('measurement budget exhausted')
    with open(result/log, 'w') as file:
        subprocess.run(command, stdout=file, stderr=subprocess.STDOUT, check=True,
                       timeout=min(limit, remaining))

metadata = {'job_id':job, 'partition':os.environ['SLURM_JOB_PARTITION'],
            'cuda_visible_devices':os.environ.get('CUDA_VISIBLE_DEVICES'),
            'python_version':sys.version, 'allocated_gpus':2, 'time_limit_seconds':110, 'max_su':2*110*50/3600,
            'balance_before_user_report':os.environ.get('ZKLA_BALANCE_BEFORE'), 'input_n':1024, 'epochs_per_trial':8}
(result/'allocation.json').write_text(json.dumps(metadata, indent=2)+'\n')
try:
    execute(['bash','tools/record_env.sh',str(result/'environment.txt')], 'record-env.log', 10)
    execute(['.cmake/bin/ctest','--test-dir','build','--output-on-failure','-R','^witness.unit$'],
            'correctness.log', 35)
    configs = [('serial-1gpu','serial','0'), ('pipeline-1gpu','pipeline','0'),
               ('pipeline-2gpu','pipeline','0,1')]
    completed=[]
    for trial in range(2):
        for name,mode,gpus in (configs if trial==0 else list(reversed(configs))):
            if deadline-time.monotonic() < 25:
                print('Stop before budget deadline; preserve completed trials.', flush=True)
                break
            run = Path('out')/f'nano5-{job}-{trial}-{name}'
            command=[sys.executable,'pipeline/run.py',*map(str,sorted(Path('out/epochs-1024').glob('*.json'))),
                     '--keys','out/keys-1024','--backend','gpu','--prover','out/pipeline_prover_gpu',
                     '--mode',mode,'--placement','dedicated','--gpus',gpus,'--epochs','8','--warmup','1','--timeout','25',
                     '--queue-depth','2','--prover-threads','8','--out',str(run)]
            print(f'Begin trial {trial} {name}', flush=True)
            execute(command, f'{trial}-{name}.log', 45)
            for src,suffix in [('summary.json','summary.json'),('epochs.csv','epochs.csv'),('trace.json','trace.json')]:
                (result/f'{trial}-{name}-{suffix}').write_bytes((run/src).read_bytes())
            summary=json.loads((run/'summary.json').read_text())
            summary.update(config=name,trial=trial)
            completed.append(summary)
            print(f"Completed: {summary['epochs_per_second']:.4f} epochs/s; {summary['verified_proofs']} verified", flush=True)
    if not completed:
        raise RuntimeError('No measurement completed within the budget')
    (result/'completion.json').write_text(json.dumps({'expected_trials':6, 'completed_trials':len(completed)},indent=2)+'\n')
    comparison={}
    for name,_,_ in configs:
        trials=[r for r in completed if r['config']==name]
        if trials:
            rates=[r['epochs_per_second'] for r in trials]
            comparison[name]={'trials':len(trials),'epochs_s_median':statistics.median(rates),
                              'epochs_s_min':min(rates),'epochs_s_max':max(rates),
                              'verified_proofs':sum(r['verified_proofs'] for r in trials)}
    (result/'comparison.json').write_text(json.dumps(comparison,indent=2)+'\n')
    # Copies from serial/pipelined scheduling must match for each corresponding epoch.
    for epoch in range(8):
        witnesses=[(Path('out')/f"nano5-{job}-{r['trial']}-{r['config']}"/f'epoch-{epoch:06d}.bin').read_bytes()
                   for r in completed]
        if witnesses and any(w!=witnesses[0] for w in witnesses):
            raise RuntimeError('witness bytes differ between schedules/devices')
    print('PASS: all completed schedules produce identical witness bytes',flush=True)
except BaseException as e:
    (result/'FAILED.txt').write_text(str(e)+'\n')
    raise
finally:
    elapsed=time.monotonic()-start
    (result/'driver-time.json').write_text(json.dumps({'elapsed_seconds':elapsed},indent=2)+'\n')
