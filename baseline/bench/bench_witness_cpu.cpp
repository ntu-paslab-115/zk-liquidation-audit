// Benchmark of the CPU witness generation (member 6). One CSV row per (variant, threads, n).
//
// usage: bench_witness_cpu [--log-min 10] [--log-max 16] [--reps 20] [--min-ms 300] [--warmup 3]
//                          [--warmup-ms 300] [--variants scalar,omp] [--threads 1,2,4,8,16,32,36]
//                          [--out file.csv] [--append 1] [--round 1]
//   scalar runs with 1 thread only (the --threads list applies to omp). n up to 2^24 (body 2.7 GB).
//   --append 1: append to --out without a header line (scripts/run_bench.sh puts both modules in one CSV).
//   --round: written to the `round` column (scripts/run_bench.sh repeats the sweep and numbers the rounds).
//
// Method, per (variant, threads, n):
//   - Input: the same synthetic accounts as member 2's witness/tools/bench_witness.cu (synth: mt19937_64
//     seed 42, price 2000000000, block 123), SoA host arrays, root = zeros (as there).
//   - Output buffer allocated and written once before timing (no page faults in the timed runs).
//   - Correctness gate: before timing, every omp body and unhealthy count must equal scalar's.
//   - Untimed runs for at least `warmup` runs and `warmup-ms` milliseconds, then timed runs of
//     build_witness_cpu (host steady_clock, each run on its own) for at least `reps` runs and `min-ms`
//     milliseconds (bench_timing.h explains why by time; this benchmark is where the problem showed). Timed
//     region: the whole body plus the health check. This is the CPU counterpart of the GPU's kernel_us
//     (member 2's bench); the GPU additionally copies the accounts in (h2d_us) and the body out (d2h_us).
//   - Reported: median, min, max in milliseconds, and the numbers of timed and untimed runs. Bytes written
//     per run: (3 + 5n) * 32.
#include <omp.h>

#include <algorithm>
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <random>
#include <string>
#include <vector>

#include "bench_timing.h"
#include "cpu_baseline.h"

using zkla::cpu::AccountsView;
using zkla::cpu::WitnessVariant;

namespace {

struct Args {
  int log_min = 10, log_max = 16, round = 1;
  zkla::cpu::bench::TimingOptions timing;
  std::vector<std::string> variants = {"scalar", "omp"};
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
  fprintf(stderr, "bench_witness_cpu: %s\nsee the top of bench/bench_witness_cpu.cpp for usage\n", msg);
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
  if (a.log_min < 0 || a.log_max > 24 || a.log_min > a.log_max) usage("need 0 <= log-min <= log-max <= 24");
  if (a.timing.reps < 1 || a.timing.warmup < 0 || a.timing.min_ms < 0 || a.timing.warmup_ms < 0)
    usage("need reps >= 1, warmup >= 0, min-ms >= 0, warmup-ms >= 0");
  if (a.round < 1) usage("need round >= 1");
  for (auto& v : a.variants)
    if (v != "scalar" && v != "omp") usage(("unknown variant " + v).c_str());
  for (int t : a.threads)
    if (t < 1) usage("threads must be >= 1");
  if (a.append && a.out.empty()) usage("--append needs --out");
  return a;
}

// Same as synth() in witness/tools/bench_witness.cu.
struct Accounts {
  uint64_t price = 2000000000ull, block_number = 123;
  std::vector<uint64_t> id, collateral, size_abs, entry_price;
  std::vector<uint8_t> is_short;
  explicit Accounts(size_t n) : id(n), collateral(n), size_abs(n), entry_price(n), is_short(n) {
    std::mt19937_64 rng(42);
    for (size_t i = 0; i < n; i++) {
      id[i] = uint64_t(i);
      collateral[i] = 100000000ULL + rng() % 900000000ULL;
      size_abs[i] = rng() % 3000000ULL;
      entry_price[i] = 1800000000ULL + rng() % 400000000ULL;
      is_short[i] = uint8_t(rng() & 1);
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
    fprintf(stderr, "bench_witness_cpu: WARNING OMP_PLACES / OMP_PROC_BIND not set; threads may share cores\n");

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
    const size_t n = size_t(1) << lg;
    const Accounts acc(n);
    const size_t bytes = zkla::cpu::witness_body_bytes_cpu(n);
    std::vector<uint8_t> ref(bytes), body(bytes);
    const long long ref_bad = zkla::cpu::build_witness_cpu(acc.view(), n, acc.price, acc.block_number, nullptr,
                                                           ref.data(), WitnessVariant::Scalar);

    for (const std::string& vname : args.variants) {
      const WitnessVariant var = vname == "scalar" ? WitnessVariant::Scalar : WitnessVariant::Omp;
      const std::vector<int> tlist = var == WitnessVariant::Scalar ? std::vector<int>{1} : args.threads;
      for (int t : tlist) {
        omp_set_num_threads(t);
        std::fill(body.begin(), body.end(), 0xAB);
        const long long bad =
            zkla::cpu::build_witness_cpu(acc.view(), n, acc.price, acc.block_number, nullptr, body.data(), var);
        if (bad != ref_bad || std::memcmp(body.data(), ref.data(), bytes) != 0) {
          fprintf(stderr, "bench_witness_cpu: %s with %d threads differs from scalar at n = %zu; no numbers written\n",
                  vname.c_str(), t, n);
          return 1;
        }
        const auto r = zkla::cpu::bench::measure(
            [&] {
              zkla::cpu::build_witness_cpu(acc.view(), n, acc.price, acc.block_number, nullptr, body.data(), var);
            },
            args.timing);
        const std::vector<double>& ms = r.ms;
        fprintf(out, "\"%s\",\"%s\",witness,%s,%d,%zu,%zu,%d,%.5f,%.5f,%.5f,%d\n", cpu.c_str(), compiler.c_str(),
                vname.c_str(), t, n, ms.size(), r.warmup_runs, median(ms), *std::min_element(ms.begin(), ms.end()),
                *std::max_element(ms.begin(), ms.end()), args.round);
        fflush(out);
        const double med = median(ms);
        fprintf(stderr, "  witness n = 2^%-2d %-6s %2d threads  median %.4f ms  (%zu runs, %.1f GB/s written)\n",
                lg, vname.c_str(), t, med, ms.size(), double(bytes) / (med * 1e6));
      }
    }
  }
  if (out != stdout) fclose(out);
  return 0;
}
