#!/usr/bin/env python3
"""Deterministic healthy snapshots with both long/short accounts (fully populated)."""
import argparse
import json
from pathlib import Path
p=argparse.ArgumentParser()
p.add_argument('--n',type=int,default=1024)
p.add_argument('--epochs',type=int,default=4)
p.add_argument('--out',required=True)
a=p.parse_args()
if a.n<1 or a.n>65536 or a.n&(a.n-1) or a.epochs<1: p.error('invalid n or epochs')
out=Path(a.out); out.mkdir(parents=True,exist_ok=False)
for epoch in range(a.epochs):
    data={'version':1,'block_number':123+epoch,'price':str(2000000000+epoch*100),
          'maintenance_margin_bps':500,'decimals':dict(collateral=6,size=6,price=6),'n':a.n,
          'accounts':[dict(id=i,collateral=str(500000000+i+epoch),
                           size=str(1500000*(-1 if i%2 else 1)),entry_price='1950000000') for i in range(a.n)]}
    (out/f'accounts-{epoch:04d}.json').write_text(json.dumps(data)+'\n')
