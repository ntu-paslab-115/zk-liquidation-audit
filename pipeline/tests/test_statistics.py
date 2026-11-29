#!/usr/bin/env python3
"""Check the exact paired test against SciPy's implementation (local validation only)."""
import math
from pathlib import Path
import sys
import numpy as np
from scipy.stats import permutation_test
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from paired_benchmark import analyze

for logs in [np.log([1.5]*10),np.array([.1,-.1]*5),np.log([1.2,1.1,.9,1.4,1.3,.8,1.6,1.1,1.2,1.3])]:
    pairs=[{'baseline':{'epochs_per_second':1,'verified_proofs':1},
            'optimized':{'epochs_per_second':math.exp(float(x)),'verified_proofs':1}} for x in logs]
    ours=analyze(pairs,10)
    reference=permutation_test((logs,),np.mean,permutation_type='samples',n_resamples=np.inf,alternative='two-sided')
    assert abs(ours['exact_paired_permutation_two_sided_p']-reference.pvalue)<1e-12
    if np.all(logs==logs[0]):
        assert np.allclose(ours['paired_percentile_bootstrap_95ci'],[1.5,1.5])
        assert ours['meets_predeclared_criterion']
    if abs(np.mean(logs))<1e-12: assert not ours['meets_predeclared_criterion']
try: analyze(pairs,11)
except ValueError: pass
else: raise AssertionError('incomplete experiment accepted')
print('PASS: exact p-values agree with SciPy; no-effect and incomplete experiments rejected')
