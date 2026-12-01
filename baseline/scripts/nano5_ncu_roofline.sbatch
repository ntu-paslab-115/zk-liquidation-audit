#!/usr/bin/env bash
# Nano 5, one H100: Nsight Compute profiles of member 1's Merkle kernels and member 2's witness kernels, for
# the roofline and the "memory- or compute-bound" question (member 6). Also a plain timing run of both GPU
# benchmarks on the same node and build, as a reference next to the profiles (the official GPU timings remain
# members 1's and 2's runs).
#
# Before: baseline/scripts/nano5_ncu_check.sbatch passed (counters readable), and on the login node
#   module load gcc/11.5.0 cuda/12.4 && baseline/scripts/build_gpu_benches.sh
# Run from the repo root:  sbatch baseline/scripts/nano5_ncu_roofline.sbatch
# Output: results/ncu/nano5_H100_<job>/ (copy it back to the lab machine; *.ncu-rep opens in the Nsight
# Compute GUI) and ncu-roofline-<job>.log. Agree on SU with member 4 before submitting.
#
# What is profiled, at n = 2^10 (where the 36-core CPU baseline is faster) and 2^16:
#   merkle_fused  : --variants fused --tiles 256 --layout soa (what build_merkle_soa and the pipeline use)
#   merkle_naive  : --variants naive --layout soa (one kernel per level; for comparison)
#   witness       : naive, coalesced and staged kernels (bench_witness launches each 4 times; all profiled)
# ncu settings: --set full (all sections, including SpeedOfLight, Compute/MemoryWorkloadAnalysis,
# InstructionStats, Occupancy, WarpStateStats, SourceCounters) plus the integer-instruction, pipe and byte
# counters below for an integer roofline (Poseidon2 has no floating point; the built-in roofline chart counts
# only floating-point work). ncu defaults kept: clocks locked to base (--clock-control base) and caches flushed
# before each replay pass (--cache-control all), so durations from ncu are not the benchmark times.
#SBATCH --job-name=zkla-ncu
#SBATCH --account=ACD115218
#SBATCH --partition=dev
#SBATCH --nodes=1
#SBATCH --ntasks=1
#SBATCH --cpus-per-task=4
#SBATCH --mem=32G
#SBATCH --gres=gpu:1
#SBATCH --time=00:20:00
#SBATCH --output=ncu-roofline-%j.log
set -uo pipefail
cd "${SLURM_SUBMIT_DIR:?}"
module load gcc/11.5.0 cuda/12.4
M=build/merkle_tree/bench_merkle
W=build/witness/bench_witness
for b in $M $W; do
  [ -x "$b" ] || { echo "missing $b: run baseline/scripts/build_gpu_benches.sh first"; exit 1; }
done
OUT="results/ncu/nano5_H100_${SLURM_JOB_ID:-manual}"
mkdir -p "$OUT"
echo "host: $(hostname)  date: $(date -Is)  out: $OUT"

tools/record_env.sh "$OUT/env.txt" > /dev/null
{
  echo; echo "## ncu"; command -v ncu; ncu --version
  echo; echo "## clocks"; nvidia-smi -q -d CLOCK
} >> "$OUT/env.txt" 2>&1

# Extra counters, kept only if this ncu knows them for the H100 (an unknown name would abort every profile).
ncu --query-metrics --chip gh100 > "$OUT/metrics_gh100.txt" 2>&1
extra=()
for m in sm__sass_thread_inst_executed_op_integer_pred_on sm__inst_executed_pipe_alu sm__inst_executed_pipe_fma \
         sm__inst_executed_pipe_fmaheavy sm__inst_executed_pipe_fmalite dram__bytes lts__t_bytes; do
  if grep -q "^$m " "$OUT/metrics_gh100.txt"; then extra+=("$m.sum" "$m.sum.peak_sustained")
  else echo "note: $m not available, skipped"; fi
done
extra+=(sm__cycles_elapsed.avg.per_second gpu__time_duration.sum)
METRICS=$(IFS=,; echo "${extra[*]}")
echo "extra metrics: $METRICS"

prof() {  # prof <name> <command...>: full profile, then the raw metrics as CSV
  local name=$1; shift
  echo "== $(date +%T) $name: $*"
  ncu --set full --metrics "$METRICS" --import-source yes -f -o "$OUT/$name" "$@" > "$OUT/$name.log" 2>&1
  echo "   exit $? ($(grep -c '==PROF== Profiling' "$OUT/$name.log") kernel launches profiled)"
  ncu --import "$OUT/$name.ncu-rep" --page raw --csv > "$OUT/$name.raw.csv" 2>> "$OUT/$name.log"
}

for lg in 10 16; do
  prof "merkle_fused_soa_2p$lg" $M --log-min $lg --log-max $lg --reps 1 --warmup 0 --variants fused --tiles 256 --layout soa
  prof "merkle_naive_soa_2p$lg" $M --log-min $lg --log-max $lg --reps 1 --warmup 0 --variants naive --layout soa
  prof "witness_2p$lg" $W --runs 1 --min-log $lg --max-log $lg
done

echo "== $(date +%T) timing runs (no profiler)"
$M --log-min 10 --log-max 16 --variants naive,naive_graph,fused,fused_strided --tiles 32,64,128,256,512 \
  --layout aos,soa --out "$OUT/bench_merkle_timing.csv" 2> "$OUT/bench_merkle_timing.log"
echo "   bench_merkle exit $?"
$W --runs 50 --min-log 10 --max-log 16 > "$OUT/bench_witness_timing.csv" 2> "$OUT/bench_witness_timing.log"
echo "   bench_witness exit $?"
ls -la "$OUT"
echo "done $(date -Is)"
