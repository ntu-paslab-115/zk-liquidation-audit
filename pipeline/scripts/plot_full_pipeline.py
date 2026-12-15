#!/usr/bin/env python3
"""Draw the first full-pipeline batch from recorded host timestamps, in two time scales."""
from pathlib import Path
import csv
import gzip

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.patches import Rectangle


ROOT = Path(__file__).resolve().parents[1] / 'results/ablation-20261215/nano5'
INK, MUTED, PREP, WORK, ALT, FOCUS = '#122c42', '#425d72', '#087768', '#23558a', '#396e9c', '#b54a12'


def read_batch():
    with gzip.open(ROOT/'epochs.csv.gz', 'rt') as f:
        rows = [r for r in csv.DictReader(f) if r['case'] == 'd' and r['block'] == '0']
    data = sorted((int(r['epoch']), int(r['prover_worker'])+1,
                   *[float(r[key]) for key in ('start_ms', 'prepared_ms', 'prove_start_ms', 'end_ms')])
                  for r in rows)
    assert [e[0] for e in data] == list(range(48))
    assert [e[1] for e in data[:8]] == list(range(1, 9))
    assert all(a < b <= c < d for _, _, a, b, c, d in data)
    for pid in range(1, 9):
        jobs = [r for r in data if r[1] == pid]
        assert all(a[-1] <= b[-2] for a, b in zip(jobs, jobs[1:]))
    return data


def draw(data, chinese):
    def tr(zh, en):
        return zh if chinese else en

    plt.rcParams.update({'font.family': ['DejaVu Sans', 'Noto Sans CJK JP'] if chinese else 'DejaVu Sans',
                         'text.color': INK, 'font.size': 11, 'pdf.fonttype': 42})
    fig = plt.figure(figsize=(12.6, 9.45), facecolor='white')
    fig.text(.042, .942, tr('完整 Pipeline', 'Full pipeline') + '   /   8 provers × 2 threads',
             fontsize=22, weight='bold')
    fig.text(.043, .906, tr('共用 1 張 H100 和 16 個 CPU   ·   N = 1,024   ·   第 1 輪實測   ·   E0–E47 代表 48 個 epoch',
                            '1 shared H100   ·   16 CPUs   ·   N = 1,024   ·   Measured batch 1   ·   E0–E47 denote 48 epochs'),
             fontsize=12, color=MUTED)
    _, pid, _, ready, dispatch, _ = data[8]
    finish = max(r[-1] for r in data)
    n = data[7][-2]

    def panel(pos, tag, title, note, xmax, ticks):
        fig.text(.043, pos, tag, color=PREP, weight='bold', fontsize=15)
        fig.text(.082, pos, title, weight='bold', fontsize=15)
        fig.text(.958, pos, note, color=MUTED, fontsize=11.5, ha='right')
        ax = fig.add_axes([.129, pos-.298, .83, .274])
        ax.set_xlim(0, xmax)
        ax.set_ylim(8.52, -.56)
        ax.set_yticks(range(9), ['Prep']+[f'Prover {i}' for i in range(1, 9)])
        ax.set_xticks(ticks)
        ax.tick_params(length=0, pad=7, colors=MUTED, labelsize=10.5)
        ax.set_axisbelow(True)
        ax.grid(axis='x', color='#dce5ea', lw=.8)
        ax.spines[:].set_visible(False)
        for lane in range(9):
            ax.axhspan(lane-.375, lane+.375, color='#f2f6f9', lw=0, zorder=-1)
        return ax

    def bar(ax, lane, start, end, color, label, center=True):
        ax.add_patch(Rectangle((start, lane-.38), end-start, .76, fc=color, ec='white', lw=.85))
        x = (start+end)/2 if center else start+.62
        ax.text(x, lane, label, va='center', ha='center' if center else 'left',
                color='white', fontsize=10.5, weight='bold')

    ax = panel(.846, 'A', tr(f'前 {ready:.1f} ms，準備好就交給空閒的 prover', f'First {ready:.1f} ms of dispatch'),
               tr(f'{n:.1f} ms 時，8 個 prover 都已接到工作', f'All 8 provers have work by {n:.1f} ms'),
               ready, list(range(0, 37, 4)))
    for e, p, start, done, sent, end in data[:9]:
        bar(ax, 0, start, done, FOCUS if e == 8 else PREP, f'E{e}')
        if e < 8:
            bar(ax, p, sent, ready+.1, WORK, f'E{e}', center=False)
            ax.annotate('', xy=(sent, p-.36), xytext=(sent, .38),
                        arrowprops=dict(arrowstyle='-|>', color=PREP, lw=1.2, shrinkA=0, shrinkB=0))
    fig.text(.129, .489, tr('綠色為 Merkle 和 witness 準備。藍色為 prover 處理請求的時間，右端截斷後仍在執行。',
                            'Green shows Merkle and witness preparation. Blue requests continue beyond the right edge.'),
             color=MUTED, fontsize=10.6)

    ax = panel(.425, 'B', tr('完整批次，48 個 epoch 的分配', 'All 48 epochs by prover'),
               tr(f'準備完成於 {data[-1][3]:.1f} ms   ·   最後一張 proof 在 {finish/1000:.3f} s 完成',
                  f'Prep finished at {data[-1][3]:.1f} ms   ·   Last proof finished at {finish/1000:.3f} s'),
               finish/1000, [i/2 for i in range(11)])
    bar(ax, 0, 0, data[-1][3]/1000, PREP, '48')
    ax.text(.30, 0, tr('份 witness 全部備妥', 'witnesses prepared'), va='center', color=PREP, weight='bold')
    for e, p, _, _, sent, end in data:
        bar(ax, p, sent/1000, end/1000, FOCUS if e == 8 else (WORK if p%2 else ALT), f'E{e}')
    ax.set_xticks([i/2 for i in range(11)], [f'{i/2:g} s' for i in range(11)])
    fig.text(.043, .057,
             tr(f'E8 在 {ready:.1f} ms 備妥，等了 {dispatch-ready:.1f} ms，直到 Prover {pid} 完成 E2 才接手。',
                f'E8 was ready at {ready:.1f} ms and waited {dispatch-ready:.1f} ms for Prover {pid} to finish E2.'),
             fontsize=11.7, color=FOCUS, weight='bold')
    fig.text(.043, .022,
             tr('每個 prover 限用 2 個 solver threads。長條包含載入、求解、證明、驗證與寫檔。8 個 prover 分時使用同一張 H100。',
                'Bars include loading, solving, proving, verification and writing. GPU contexts share the H100 in time slices.'),
             fontsize=10.5, color=MUTED)
    name = 'full-pipeline-zh' if chinese else 'full-pipeline'
    for ext in ('png', 'pdf'):
        fig.savefig(ROOT/f'{name}.{ext}', dpi=180)
    plt.close(fig)


if __name__ == '__main__':
    rows = read_batch()
    for zh in (True, False):
        draw(rows, zh)
