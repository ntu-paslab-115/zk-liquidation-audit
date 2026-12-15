#!/usr/bin/env python3
"""Measure simultaneous GPU kernel intervals across distinct prover processes."""
import argparse
from collections import Counter
import csv
import gzip
import json
from pathlib import Path
import sqlite3


def concurrency(intervals):
    """Duration at each active PID count, counting a PID once across its streams."""
    events = []
    for start, end, pid in intervals:
        if end > start:
            events.extend(((start, 1, pid), (end, -1, pid)))
    active, elapsed = Counter(), Counter()
    previous = None
    for stamp, delta, pid in sorted(events):
        if previous is not None and stamp > previous:
            elapsed[len(active)] += stamp - previous
        active[pid] += delta
        if not active[pid]:
            del active[pid]
        previous = stamp
    return {n: elapsed[n] for n in sorted(elapsed) if n > 0}


def context_slices(db, pids, begin, end):
    """Pair restore/start and save/end independently for each GPU context."""
    markers = db.execute("""
        SELECT timestamp, tag, (globalPid >> 24) & 16777215, contextId
        FROM GPU_CONTEXT_SWITCH_EVENTS
        WHERE gpuId=0 AND tag IN (7,8) ORDER BY timestamp""")
    open_at, slices = {}, []
    for ts, tag, pid, ctx in markers:
        if pid not in pids:
            continue
        key = pid, ctx
        if tag == 8:
            if key in open_at:
                raise ValueError('Missing save-end event')
            open_at[key] = ts
        else:
            start, stop = max(begin, open_at.pop(key)), min(end, ts)
            if stop > start:
                slices.append((start-begin, stop-begin, pid, ctx))
    if open_at or {s[2] for s in slices} != set(pids):
        raise ValueError('Incomplete GPU scheduling data')
    return sorted(slices)


def extract(db, name, pids, prep_pids):
    # The scheduler encloses just the measured batch in one named NVTX range.
    (begin, end), = db.execute('SELECT start, end FROM NVTX_EVENTS WHERE text=? AND end>start', (name,))
    rows = []
    for a, b, global_pid, device, context, stream, kernel in db.execute('''
        SELECT k.start,k.end,k.globalPid,k.deviceId,k.contextId,k.streamId,s.value
        FROM CUPTI_ACTIVITY_KIND_KERNEL k JOIN StringIds s ON s.id=k.shortName
        WHERE k.start >= ? AND k.end <= ? ORDER BY k.start''', (begin, end)):
        pid = (global_pid >> 24) & 0xffffff
        if pid not in pids and pid not in prep_pids:
            raise ValueError(f'Unknown CUDA PID {pid} in {name}')
        role = 'prep' if pid in prep_pids else f'P{pids.index(pid)+1}'
        rows.append((name, a-begin, b-begin, pid, role, device, context, stream, kernel))
    if len({row[5] for row in rows}) != 1 or {row[3] for row in rows if row[4] != 'prep'} != set(pids):
        raise ValueError(f'Expected all selected provers on one device in {name}')
    intervals = [(r[1], r[2], r[3]) for r in rows]
    proof = [(a, b, pid) for a, b, pid in intervals if pid in pids]
    active = concurrency(proof)
    union = sum(active.values())
    overlap = union - active.get(1, 0)
    # Count changes in PID across GPU kernel start timestamps. This describes
    # interleaving, independent of simultaneous execution.
    transitions = sum(x[2] != y[2] for x, y in zip(proof, proof[1:]))
    slices = context_slices(db, pids, begin, end)
    scheduled = concurrency([s[:3] for s in slices])
    switches = sum(x[2] != y[2] for x, y in zip(slices, slices[1:]))
    return rows, slices, dict(nvtx_start_ns=begin, duration_ns=end-begin, provers=pids,
                      context_slices=len(slices), scheduled_pid_transitions=switches,
                      context_overlap_ns=sum(v for n, v in scheduled.items() if n > 1),
                      context_time_by_pid_count_ns=scheduled,
                      kernels=len(proof), kernels_by_pid=dict(Counter(p for a, b, p in proof)),
                      distinct_prover_pids_active_ns=active, prover_union_ns=union,
                      concurrent_prover_ns=overlap, concurrent_fraction_of_union=overlap/union,
                      prover_duty=union/(end-begin), all_kernel_duty=sum(concurrency(intervals).values())/(end-begin),
                      pid_transitions=transitions)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('root', type=Path)
    cli.add_argument('--timing', type=Path, help='timing directory when profiling a separate job')
    cli.add_argument('--out', type=Path, required=True)
    args = cli.parse_args()
    profile = args.root/'profile'
    protocol = json.loads((profile/'protocol.json').read_text())
    timing = args.timing or args.root/'timing'
    main_protocol = json.loads((timing/'protocol.json').read_text())
    for field in ('n', 'inputs_sha256', 'keys_sha256', 'configs'):
        if protocol[field] != main_protocol[field]:
            raise ValueError(f'Profiling protocol mismatch for {field}')
    if len(protocol['cpus']) != 16 or protocol['device']['name'] != main_protocol['device']['name']:
        raise ValueError('Unexpected CPU budget or GPU model')
    changed = {k for k, v in main_protocol['source_and_binary_sha256'].items()
               if protocol['source_and_binary_sha256'].get(k) != v}
    allowed = {'out/ablation_gpu', 'out/gnark-overlay/main.go'} if args.timing else set()
    if changed - allowed:
        raise ValueError(f'Unexpected changes in profiled build: {changed - allowed}')
    workers = json.loads((profile/'workers.json').read_text())
    preps = [r['prep'] for r in workers.values()]
    db = sqlite3.connect(f'file:{args.root}/kernels.sqlite?mode=ro')
    args.out.mkdir(exist_ok=True, parents=True)
    (args.out/'profile-protocol.json').write_text(json.dumps(protocol, indent=2) + '\n')
    stats = {}
    with gzip.open(args.out/'kernels.csv.gz', 'wt', newline='') as f, \
            (args.out/'context-slices.csv').open('w', newline='') as cs:
        context = csv.writer(cs, lineterminator='\n')
        context.writerow(['case', 'start_ns', 'end_ns', 'pid', 'role', 'gpu_context'])
        w = csv.writer(f, lineterminator='\n')
        w.writerow(['case', 'start_ns', 'end_ns', 'pid', 'role', 'device', 'context', 'stream', 'kernel'])
        for name in protocol['orders'][0]:
            cfg = protocol['configs'][name]
            pids = workers[str(cfg['threads'])]['provers'][:cfg['k']]
            rows, slices, stats[name] = extract(db, name, pids, preps)
            w.writerows(rows)
            for a, b, pid, ctx in slices:
                context.writerow([name, a, b, pid, f'P{pids.index(pid)+1}', ctx])
    db.close()
    (args.out/'kernel-statistics.json').write_text(json.dumps(stats, indent=2) + '\n')
    print(json.dumps(stats, indent=2))


if __name__ == '__main__':
    main()
