// Timing loop shared by bench_merkle_cpu and bench_witness_cpu (member 6).
//
// Why the loop runs for a minimum time and not only a minimum count: the cores change their clock. On A1
// (Xeon w9-3475X, intel_pstate; we have no root to fix the clock) one thread computing the witness at
// n = 2^16 needs the same 2.83 million cycles in every run (perf), but took 964 us in runs 1-3 (2.9 GHz),
// 764 us in runs 4-23 (3.7 GHz) and 698 us after that (4.1 GHz); with 20 ms idle between runs the core stayed
// near 1.5 GHz (1.8-2.1 ms per run). With 3 untimed and 20 timed runs, a 30 us witness configuration lasts
// about 1 ms, all of it while the clocks rise, and the median moved by up to 3.7x between two runs of the
// benchmark. With multiple threads the slowest core decides (static schedule), and the cores other than the
// main thread's were idle just before. Running the configuration for >= 300 ms before timing brought that
// spread down to 1.2-1.5x; what remains is the clock moving between turbo levels (3.3 to 4.1 GHz seen with one
// thread) and other users' jobs, which is why scripts/run_bench.sh repeats the whole sweep in rounds.
#pragma once

#include <chrono>
#include <vector>

namespace zkla::cpu::bench {

struct TimingOptions {
  int warmup = 3;          // at least this many untimed runs ...
  double warmup_ms = 300;  // ... and at least this many milliseconds of them
  int reps = 20;           // at least this many timed runs ...
  double min_ms = 300;     // ... and at least this many milliseconds of them
  int max_reps = 1000000;  // no more timed runs than this once `reps` is reached (memory for tiny n)
};

struct Timing {
  std::vector<double> ms;  // one entry per timed run
  int warmup_runs = 0;
};

// Calls run() back to back: untimed until both warm-up minimums are met, then timed until both timing
// minimums are met. Each timed run is measured on its own with steady_clock.
template <class F>
Timing measure(F&& run, const TimingOptions& o) {
  using clk = std::chrono::steady_clock;
  const auto elapsed_ms = [](clk::time_point t0) {
    return std::chrono::duration<double, std::milli>(clk::now() - t0).count();
  };
  Timing r;
  const auto w0 = clk::now();
  while (r.warmup_runs < o.warmup || elapsed_ms(w0) < o.warmup_ms) {
    run();
    r.warmup_runs++;
  }
  const auto m0 = clk::now();
  while (int(r.ms.size()) < o.reps || (elapsed_ms(m0) < o.min_ms && int(r.ms.size()) < o.max_reps)) {
    const auto t0 = clk::now();
    run();
    const auto t1 = clk::now();
    r.ms.push_back(std::chrono::duration<double, std::milli>(t1 - t0).count());
  }
  return r;
}

}  // namespace zkla::cpu::bench
