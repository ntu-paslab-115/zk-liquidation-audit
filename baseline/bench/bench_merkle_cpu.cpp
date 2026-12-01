// Benchmark of the CPU Merkle tree (member 6). One CSV row per (variant, threads, n).
//
// usage: bench_merkle_cpu [--log-min 10] [--log-max 16] [--reps 20] [--min-ms 300] [--warmup 3]
//                         [--warmup-ms 300] [--variants scalar,omp,omp_avx512] [--threads 1,2,4,8,16,32,36]
//                         [--out file.csv] [--append 1] [--round 1]
//   scalar runs with 1 thread only (the --threads list applies to omp and omp_avx512). Default variants:
//   all three, without omp_avx512 on a CPU without AVX-512 IFMA (asking for it there is an error).
//   --append 1: append to --out without a header line (scripts/run_bench.sh puts both modules in one CSV).
//   --round: written to the `round` column (scripts/run_bench.sh repeats the sweep and numbers the rounds).
//
// Method, per (variant, threads, n):
//   - Input: the same deterministic accounts as merkle_tree/bench/bench_merkle.cu (fill_accounts), in SoA
//     host arrays. Tree buffer allocated and touched once, outside timing. No JSON parsing is timed.
//   - Correctness gate: before timing, every omp tree must equal the scalar tree; otherwise abort.
//   - Untimed runs for at least `warmup` runs and `warmup-ms` milliseconds, then timed runs of
//     build_merkle_cpu (host steady_clock, each run on its own) for at least `reps` runs and `min-ms`
//     milliseconds (bench_timing.h explains why by time). Timed region: the whole build, leaves + all levels
//     + conversion to standard form (the same output as the GPU's kernel_ms; the GPU additionally reports the
//     host-to-device copy, which the CPU does not need).
//   - Reported: median, min, max in milliseconds, and the numbers of timed and untimed runs.
//
// Thread placement: set OMP_PLACES=cores OMP_PROC_BIND=close (scripts/run_bench.sh does), so each thread
// gets its own physical core. Record the environment with tools/record_env.sh.
#include <omp.h>

#include <algorithm>
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <string>
#include <vector>

#include "bench_timing.h"
#include "cpu_baseline.h"

using zkla::cpu::AccountsView;
using zkla::cpu::Fr;
using zkla::cpu::MerkleVariant;

namespace {

struct Args {
  int log_min = 10, log_max = 16, round = 1;
  zkla::cpu::bench::TimingOptions timing;
  std::vector<std::string> variants;  // empty = default (see parse)
  std::vector<int> threads = {1, 2, 4, 8, 16, 32, 36};
  std::string out;  // empty = stdout
  bool append = false;
};

std::vector<std::string> split(const std::string& s) {
  std::vector<std::string> v;
  size_t i = 0;
  while (i <= s.size()) {
    size_t j = s.find(',', i);
    if (j == std::string::npos) j = s.size();
    if (j > i) v.push_back(s.substr(i, j - i));
    i = j + 1;
  }
  return v;
}

[[noreturn]] void usage(const char* msg) {
  fprintf(stderr, "bench_merkle_cpu: %s\nsee the top of bench/bench_merkle_cpu.cpp for usage\n", msg);
  exit(2);
}

Args parse(int argc, char** argv) {
  Args a;
  for (int i = 1; i < argc; i++) {
    std::string k = argv[i];
    if (i + 1 >= argc) usage(("missing value for " + k).c_str());
    std::string v = argv[++i];
    if (k == "--log-min") a.log_min = atoi(v.c_str());
    else if (k == "--log-max") a.log_max = atoi(v.c_str());
    else if (k == "--reps") a.timing.reps = atoi(v.c_str());
    else if (k == "--min-ms") a.timing.min_ms = atof(v.c_str());
    else if (k == "--warmup") a.timing.warmup = atoi(v.c_str());
    else if (k == "--warmup-ms") a.timing.warmup_ms = atof(v.c_str());
    else if (k == "--variants") a.variants = split(v);
    else if (k == "--out") a.out = v;
    else if (k == "--append") a.append = atoi(v.c_str()) != 0;
    else if (k == "--round") a.round = atoi(v.c_str());
    else if (k == "--threads") {
      a.threads.clear();
      for (auto& t : split(v)) a.threads.push_back(atoi(t.c_str()));
    } else usage(("unknown option " + k).c_str());
  }
  if (a.log_min < 0 || a.log_max > 16 || a.log_min > a.log_max) usage("need 0 <= log-min <= log-max <= 16");
  if (a.timing.reps < 1 || a.timing.warmup < 0 || a.timing.min_ms < 0 || a.timing.warmup_ms < 0)
    usage("need reps >= 1, warmup >= 0, min-ms >= 0, warmup-ms >= 0");
  if (a.round < 1) usage("need round >= 1");
  if (a.variants.empty()) {
    a.variants = {"scalar", "omp"};
    if (zkla::cpu::cpu_has_avx512_ifma()) a.variants.push_back("omp_avx512");
  }
  for (auto& v : a.variants) {
    if (v != "scalar" && v != "omp" && v != "omp_avx512") usage(("unknown variant " + v).c_str());
    if (v == "omp_avx512" && !zkla::cpu::cpu_has_avx512_ifma()) usage("omp_avx512: this CPU has no AVX-512 IFMA");
  }
  for (int t : a.threads)
    if (t < 1) usage("threads must be >= 1");
  if (a.append && a.out.empty()) usage("--append needs --out");
  return a;
}

// Same as fill_accounts in merkle_tree/bench/bench_merkle.cu.
struct Accounts {
  std::vector<uint64_t> id, collateral, size_abs, entry_price;
  std::vector<uint8_t> is_short;
  explicit Accounts(uint32_t n) : id(n), collateral(n), size_abs(n), entry_price(n), is_short(n) {
    uint64_t s = 0x243F6A8885A308D3ull;
    auto next = [&]() {  // splitmix64
      uint64_t z = (s += 0x9E3779B97F4A7C15ull);
      z = (z ^ (z >> 30)) * 0xBF58476D1CE4E5B9ull;
      z = (z ^ (z >> 27)) * 0x94D049BB133111EBull;
      return z ^ (z >> 31);
    };
    for (uint32_t i = 0; i < n; i++) {
      collateral[i] = next();
      size_abs[i] = next();
      entry_price[i] = next();
      id[i] = i;
      is_short[i] = (uint8_t)(next() & 1);
    }
  }
  AccountsView view() const { return {id.data(), collateral.data(), size_abs.data(), entry_price.data(), is_short.data()}; }
};

double median(std::vector<double> v) {
  std::sort(v.begin(), v.end());
  size_t m = v.size() / 2;
  return v.size() % 2 ? v[m] : (v[m - 1] + v[m]) / 2;
}

std::string cpu_model() {
  std::ifstream f("/proc/cpuinfo");
  std::string line;
  while (std::getline(f, line))
    if (line.rfind("model name", 0) == 0) {
      size_t c = line.find(':');
      std::string m = c == std::string::npos ? line : line.substr(c + 1);
      while (!m.empty() && m.front() == ' ') m.erase(m.begin());
      return m;
    }
  return "unknown";
}

}  // namespace

int main(int argc, char** argv) {
  Args args = parse(argc, argv);
  FILE* out = stdout;
  if (!args.out.empty() && !(out = fopen(args.out.c_str(), args.append ? "a" : "w"))) {
    perror(args.out.c_str());
    return 1;
  }
  if (!getenv("OMP_PROC_BIND") || !getenv("OMP_PLACES"))
    fprintf(stderr, "bench_merkle_cpu: WARNING OMP_PLACES / OMP_PROC_BIND not set; threads may share cores\n");

  const std::string cpu = cpu_model();
#if defined(__clang__)
  const std::string compiler = std::string("clang ") + __clang_version__;
#elif defined(__GNUC__)
  const std::string compiler = std::string("gcc ") + __VERSION__;
#else
  const std::string compiler = "unknown";
#endif
  if (!args.append)
    fprintf(out, "cpu,compiler,module,variant,threads,n,reps,warmup,ms_median,ms_min,ms_max,round\n");

  for (int lg = args.log_min; lg <= args.log_max; lg++) {
    const uint32_t n = 1u << lg;
    const Accounts acc(n);
    std::vector<Fr> ref(2 * n - 1), tree(2 * n - 1);
    zkla::cpu::build_merkle_cpu(acc.view(), n, ref.data(), MerkleVariant::Scalar);

    for (const std::string& vname : args.variants) {
      const MerkleVariant var = vname == "scalar" ? MerkleVariant::Scalar
                                : vname == "omp"  ? MerkleVariant::Omp
                                                  : MerkleVariant::OmpAvx512;
      const std::vector<int> tlist = var == MerkleVariant::Scalar ? std::vector<int>{1} : args.threads;
      for (int t : tlist) {
        omp_set_num_threads(t);
        std::fill(tree.begin(), tree.end(), Fr{});
        zkla::cpu::build_merkle_cpu(acc.view(), n, tree.data(), var);
        if (std::memcmp(tree.data(), ref.data(), sizeof(Fr) * (2 * n - 1)) != 0) {
          fprintf(stderr, "bench_merkle_cpu: %s with %d threads differs from scalar at n = %u; no numbers written\n",
                  vname.c_str(), t, n);
          return 1;
        }
        const auto r = zkla::cpu::bench::measure(
            [&] { zkla::cpu::build_merkle_cpu(acc.view(), n, tree.data(), var); }, args.timing);
        const std::vector<double>& ms = r.ms;
        fprintf(out, "\"%s\",\"%s\",merkle,%s,%d,%u,%zu,%d,%.5f,%.5f,%.5f,%d\n", cpu.c_str(), compiler.c_str(),
                vname.c_str(), t, n, ms.size(), r.warmup_runs, median(ms), *std::min_element(ms.begin(), ms.end()),
                *std::max_element(ms.begin(), ms.end()), args.round);
        fflush(out);
        fprintf(stderr, "  n = 2^%-2d %-10s %2d threads  median %.3f ms  (%zu runs)\n", lg, vname.c_str(), t,
                median(ms), ms.size());
      }
    }
  }
  if (out != stdout) fclose(out);
  return 0;
}
