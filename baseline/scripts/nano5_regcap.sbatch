#!/usr/bin/env bash
# Nano 5, one H100: ablation of the fused Merkle kernel's register cap (member 1's switch
# ZKLA_FUSED_MIN_BLOCKS: 2 = cap on, the default, at most 64 registers per thread; 1 = off) for Table tab:ablation
# (member 6). A few minutes of GPU time.
#
# Before, on the login node, from the repo root:
#   module load gcc/11.5.0 cuda/12.4 && baseline/scripts/build_gpu_benches.sh
# (builds build/merkle_tree/bench_merkle and bench_merkle_nocap, and ptxas_{cap,nocap}.txt with the registers)
# Run from the repo root:  sbatch baseline/scripts/nano5_regcap.sbatch
# Output: results/merkle_regcap/nano5_H100_<job>/ and regcap-<job>.log. Agree on SU with member 4 before.
#
# Both builds, fused, tiles 256 (the default) and 512, SoA input (as the pipeline), N = 2^10 .. 2^16, member 1's
# timing (5 untimed + 50 timed runs, cudaEvent, median). Three rounds, cap and nocap alternating within each
# round, so a change of the node's clock during the job affects both builds alike.
#SBATCH --job-name=zkla-regcap
#SBATCH --account=ACD115218
#SBATCH --partition=dev
#SBATCH --nodes=1
#SBATCH --ntasks=1
#SBATCH --cpus-per-task=4
#SBATCH --mem=16G
#SBATCH --gres=gpu:1
#SBATCH --time=00:15:00
#SBATCH --output=regcap-%j.log
set -uo pipefail
cd "${SLURM_SUBMIT_DIR:?}"
module load gcc/11.5.0 cuda/12.4
for b in build/merkle_tree/bench_merkle build/merkle_tree/bench_merkle_nocap; do
  [ -x "$b" ] || { echo "missing $b: run baseline/scripts/build_gpu_benches.sh first"; exit 1; }
done
OUT="results/merkle_regcap/nano5_H100_${SLURM_JOB_ID:-manual}"
mkdir -p "$OUT"
echo "host: $(hostname)  date: $(date -Is)  out: $OUT"
tools/record_env.sh "$OUT/env.txt" > /dev/null
{ echo; echo "## clocks"; nvidia-smi -q -d CLOCK; } >> "$OUT/env.txt" 2>&1
cp build/merkle_tree/ptxas_cap.txt build/merkle_tree/ptxas_nocap.txt "$OUT/" 2>/dev/null
echo "registers per thread (ptxas, fused kernels):"
for f in "$OUT"/ptxas_cap.txt "$OUT"/ptxas_nocap.txt; do  # k_subtree<leaf pass, compact>: registers, spills (gawk)
  awk -v f="$(basename "$f" .txt)" '/Function properties for/ {match($0, /ILb(.)ELb(.)E/, m); k="k_subtree<" m[1] "," m[2] ">"}
    /spill stores/ {sp=$5} /Used [0-9]+ registers/ {print "   " f ": " k " " $5 " registers, " sp " bytes spilled"}' "$f"
done

ARGS=(--log-min 10 --log-max 16 --variants fused --tiles 256,512 --layout soa)
for r in 1 2 3; do
  for v in cap nocap; do
    b=build/merkle_tree/bench_merkle; [ $v = nocap ] && b=build/merkle_tree/bench_merkle_nocap
    echo "== $(date +%T) round $r $v"
    $b "${ARGS[@]}" --out "$OUT/${v}_r$r.csv" 2> "$OUT/${v}_r$r.log"
    echo "   exit $?"
  done
done

echo "== n = 2^16, kernel_ms_median per round (tile 256 / tile 512):"
for v in cap nocap; do
  for r in 1 2 3; do
    awk -F, -v v=$v -v r=$r '$9==65536 {t[$7]=$15} END {printf "   %-5s round %s: %s / %s\n", v, r, t[256], t[512]}' \
      "$OUT/${v}_r$r.csv"
  done
done
ls -la "$OUT"
echo "done $(date -Is)"
