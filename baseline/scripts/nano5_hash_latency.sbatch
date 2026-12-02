#!/usr/bin/env bash
# Nano 5, one H100: latency of one Poseidon2 hash in one thread (t_h) and the time of one level of n independent
# hashes, for member 1's model of the Merkle build time (member 6). A few minutes of GPU time.
#
# Before, on the login node, from the repo root:
#   module load gcc/11.5.0 cuda/12.4 && baseline/scripts/build_gpu_benches.sh
# Run from the repo root:  sbatch baseline/scripts/nano5_hash_latency.sbatch
# Output: results/hash_latency/nano5_H100_<job>/ (env.txt, round1..3.csv) and hash-latency-<job>.log.
# The benchmark is run three times (rounds), as the CPU baseline; the number for the paper is the median of the
# three t_h. Agree on SU with member 4 before submitting.
#SBATCH --job-name=zkla-hash-latency
#SBATCH --account=ACD115218
#SBATCH --partition=dev
#SBATCH --nodes=1
#SBATCH --ntasks=1
#SBATCH --cpus-per-task=4
#SBATCH --mem=16G
#SBATCH --gres=gpu:1
#SBATCH --time=00:15:00
#SBATCH --output=hash-latency-%j.log
set -uo pipefail
cd "${SLURM_SUBMIT_DIR:?}"
module load gcc/11.5.0 cuda/12.4
B=build/baseline/bench_hash_latency
[ -x "$B" ] || { echo "missing $B: run baseline/scripts/build_gpu_benches.sh first"; exit 1; }
OUT="results/hash_latency/nano5_H100_${SLURM_JOB_ID:-manual}"
mkdir -p "$OUT"
echo "host: $(hostname)  date: $(date -Is)  out: $OUT"
tools/record_env.sh "$OUT/env.txt" > /dev/null
{ echo; echo "## clocks"; nvidia-smi -q -d CLOCK; } >> "$OUT/env.txt" 2>&1

for r in 1 2 3; do
  echo "== $(date +%T) round $r"
  $B --max-log 17 > "$OUT/round$r.csv"
  echo "   exit $?"
done
echo "== t_h per round (us):"
for r in 1 2 3; do awk -F, '$2=="chain"{print "   round '"$r"': " $9 " us, " $10 " cycles, " $11 " MHz"}' "$OUT/round$r.csv"; done
ls -la "$OUT"
echo "done $(date -Is)"
