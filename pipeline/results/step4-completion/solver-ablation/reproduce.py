import hashlib,json,random,sys
from pathlib import Path
sys.path.insert(0,'pipeline');sys.path.insert(0,'pipeline/scripts')
from run import Runtime,parser
from paired_benchmark import analyze
root=Path('out/step4-completion/solver-ablation');root.mkdir()
rng=random.Random(20261128);orders=[rng.sample(['before','after'],2) for _ in range(8)]
(root/'protocol.json').write_text(json.dumps({'pairs':8,'epochs':8,'orders':orders,'threads':8,'gpus':1,'n':1024,'changed':'solver.WithNbTasks(GOMAXPROCS), same resident scheduler for both binaries'},indent=2))
runtimes={};pairs=[]
try:
    for label,binary in [('before','out/pipeline_prover_gpu-before-step4'),('after','out/pipeline_prover_gpu')]:
        cfg=parser().parse_args(['out/epochs-1024/accounts-0000.json','out/epochs-1024/accounts-0001.json','--keys','out/keys-1024','--out',str(root/f'{label}-workers'),'--backend','gpu','--prover',binary,'--gpus','0','--prover-threads','8'])
        runtimes[label]=Runtime(cfg)
    for i,order in enumerate(orders):
        pair={'pair':i,'order':order}
        for label in order:
            pair['baseline' if label=='before' else 'optimized']=runtimes[label].batch(root/f'pair-{i:02d}-{label}',epochs=8)
        pairs.append(pair);(root/'pairs.json').write_text(json.dumps(pairs,indent=2))
    (root/'statistics.json').write_text(json.dumps(analyze(pairs,8,20261128),indent=2))
finally:
    for runtime in runtimes.values():runtime.close()
