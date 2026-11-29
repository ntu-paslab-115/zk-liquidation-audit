#!/usr/bin/env python3
"""Compare recorded CUDA stream/event lifetimes in two Nsight SQLite exports."""
import argparse,json,sqlite3
from pathlib import Path
p=argparse.ArgumentParser(description=__doc__);p.add_argument('before');p.add_argument('after');p.add_argument('--out',type=Path,required=True)
a=p.parse_args();report={}
for label,file in [('before',a.before),('after',a.after)]:
    c=sqlite3.connect(f'file:{file}?mode=ro',uri=True)
    counts=dict(c.execute('SELECT s.value,count(*) FROM CUPTI_ACTIVITY_KIND_RUNTIME r JOIN StringIds s ON r.nameId=s.id WHERE r.returnValue=0 GROUP BY s.value').fetchall())
    row={}
    for kind in ('Stream','Event'):
        created=sum(v for k,v in counts.items() if k.startswith('cuda'+kind+'Create'))
        destroyed=sum(v for k,v in counts.items() if k.startswith('cuda'+kind+'Destroy'))
        row[kind]={'created':created,'destroyed':destroyed,'difference':created-destroyed}
    report[label]=row
report['scope']='Successful CUDA runtime API records in a complete capture, including initialization and process termination; not a handle-level leak detector.'
a.out.parent.mkdir(exist_ok=True,parents=True);a.out.write_text(json.dumps(report,indent=2)+'\n')
print(json.dumps(report,indent=2))
