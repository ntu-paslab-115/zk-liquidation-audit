// Latency of one Poseidon2 hash in one GPU thread (t_h), and the time of one level of n independent hashes
// (member 6, for member 1's model "build time = S * t_h while N <= p"). Uses member 1's poseidon2_compress
// (merkle_tree/include/poseidon2.cuh) unchanged, so the hash is the same code the Merkle kernels run.
//
// usage: bench_hash_latency [--chain 64] [--max-log 17] [--block 256] [--warmup-ms 300] [--min-ms 300] [--reps 20]
//
// Two measurements, CSV on stdout:
//   chain : 1 thread computes `chain` hashes, each taking the previous result as its input (x = compress(x, r)),
//           so they cannot overlap. t_h = kernel time / chain. clock64() inside the kernel counts the SM cycles
//           of the chain, so cycles per hash and the SM clock during the run (cycles / time) are reported too.
//   width : n threads (blocks of `block`, as member 1's per-level kernel k_level: 256) each compute one hash
//           from registers, n = 1, 2, 4, .., 2^max-log. The time stays near t_h while all n hashes run at once,
//           and grows once they do not; that n is the p of the model. No loads of children from memory, unlike
//           k_level, so this is the hash alone.
// Timing as in the CPU baseline (bench_timing.h): untimed runs for at least --warmup-ms (the GPU clock rises from
// idle), then at least --reps runs and --min-ms; each run is one kernel between two cudaEvents; reported: median,
// min, max (ms). Correctness: the GPU results are compared with the same compress computed on the host
// (poseidon2_compress is __host__ __device__); on a mismatch the program stops without numbers.
#include <cuda_runtime.h>

#include <algorithm>
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <vector>

#include "poseidon2.cuh"

#define CK(x)                                                                                   \
  do {                                                                                          \
    cudaError_t e_ = (x);                                                                       \
    if (e_ != cudaSuccess) {                                                                    \
      fprintf(stderr, "CUDA error %s at %s:%d: %s\n", #x, __FILE__, __LINE__, cudaGetErrorString(e_)); \
      exit(1);                                                                                  \
    }                                                                                           \
  } while (0)

namespace {

// Input of thread i: a fixed non-trivial value mixed with i, in Montgomery form (host and device).
__host__ __device__ inline fr_t seed(uint32_t i) {
  uint64_t v[4] = {0x243F6A8885A308D3ull ^ i, 0x13198A2E03707344ull, 0xA4093822299F31D0ull, 0x0082EFA98EC4E6C8ull};
  return fr_to_mont(fr_from_u64x4(v));  // the last limb keeps the value below p
}

__host__ __device__ inline fr_t right_input() {
  uint64_t v[4] = {7, 0, 0, 0};
  return fr_to_mont(fr_from_u64x4(v));
}

__global__ void k_chain(int chain, fr_t* out, long long* cycles) {
  fr_t x = seed(0);
  const fr_t r = right_input();
  const long long t0 = clock64();
  for (int i = 0; i < chain; i++) x = poseidon2_compress(x, r);
  const long long t1 = clock64();
  out[0] = x;
  *cycles = t1 - t0;
}

__global__ void k_width(uint32_t n, fr_t* out) {
  const uint32_t i = blockIdx.x * blockDim.x + threadIdx.x;
  if (i >= n) return;
  out[i] = poseidon2_compress(seed(i), right_input());
}

struct Opt {
  int chain = 64, max_log = 17, block = 256, reps = 20;
  double warmup_ms = 300, min_ms = 300;
};

Opt parse(int argc, char** argv) {
  Opt o;
  for (int i = 1; i + 1 < argc; i += 2) {
    const std::string k = argv[i];
    const char* v = argv[i + 1];
    if (k == "--chain") o.chain = atoi(v);
    else if (k == "--max-log") o.max_log = atoi(v);
    else if (k == "--block") o.block = atoi(v);
    else if (k == "--reps") o.reps = atoi(v);
    else if (k == "--warmup-ms") o.warmup_ms = atof(v);
    else if (k == "--min-ms") o.min_ms = atof(v);
    else {
      fprintf(stderr, "unknown option %s\n", k.c_str());
      exit(2);
    }
  }
  if (o.chain < 1 || o.max_log < 0 || o.max_log > 24 || o.block < 32 || o.reps < 1) {
    fprintf(stderr, "bad options\n");
    exit(2);
  }
  return o;
}

// Runs `launch` (one kernel on the default stream) untimed for warmup_ms, then timed; returns ms per run.
template <class F>
std::vector<double> measure(F&& launch, const Opt& o) {
  cudaEvent_t a, b;
  CK(cudaEventCreate(&a));
  CK(cudaEventCreate(&b));
  const auto start = std::chrono::steady_clock::now();
  auto elapsed = [&] { return std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - start).count(); };
  while (elapsed() < o.warmup_ms) {
    launch();
    CK(cudaDeviceSynchronize());
  }
  std::vector<double> ms;
  double total = 0;
  while ((int)ms.size() < o.reps || total < o.min_ms) {
    CK(cudaEventRecord(a));
    launch();
    CK(cudaEventRecord(b));
    CK(cudaEventSynchronize(b));
    float t = 0;
    CK(cudaEventElapsedTime(&t, a, b));
    ms.push_back(t);
    total += t;
    if (ms.size() >= 1000000) break;
  }
  CK(cudaGetLastError());
  CK(cudaEventDestroy(a));
  CK(cudaEventDestroy(b));
  return ms;
}

double median(std::vector<double> v) {
  std::sort(v.begin(), v.end());
  const size_t m = v.size() / 2;
  return v.size() % 2 ? v[m] : 0.5 * (v[m - 1] + v[m]);
}

}  // namespace

int main(int argc, char** argv) {
  const Opt o = parse(argc, argv);
  int dev = 0;
  CK(cudaGetDevice(&dev));
  cudaDeviceProp prop;
  CK(cudaGetDeviceProperties(&prop, dev));
  int rt = 0;
  CK(cudaRuntimeGetVersion(&rt));
  fprintf(stderr, "device: %s, %d SMs, CUDA runtime %d\n", prop.name, prop.multiProcessorCount, rt);

  const uint32_t nmax = 1u << o.max_log;
  fr_t* d_out = nullptr;
  long long* d_cycles = nullptr;
  CK(cudaMalloc(&d_out, sizeof(fr_t) * nmax));
  CK(cudaMalloc(&d_cycles, sizeof(long long)));

  printf("gpu,mode,threads,hashes_per_thread,runs,ms_median,ms_min,ms_max,us_per_hash,cycles_per_hash,sm_mhz\n");

  // ---- chain: latency of one hash ----------------------------------------------------------------------------
  {
    fr_t host = seed(0);
    const fr_t r = right_input();
    for (int i = 0; i < o.chain; i++) host = poseidon2_compress(host, r);
    k_chain<<<1, 1>>>(o.chain, d_out, d_cycles);
    CK(cudaDeviceSynchronize());
    fr_t got;
    CK(cudaMemcpy(&got, d_out, sizeof(fr_t), cudaMemcpyDeviceToHost));
    if (!fr_eq(got, host)) {
      fprintf(stderr, "MISMATCH: chain result differs from the host; no numbers written\n");
      return 1;
    }
    const auto ms = measure([&] { k_chain<<<1, 1>>>(o.chain, d_out, d_cycles); }, o);
    long long cyc = 0;
    CK(cudaMemcpy(&cyc, d_cycles, sizeof(cyc), cudaMemcpyDeviceToHost));  // cycles of the last timed run
    const double med = median(ms);
    const double us_per_hash = 1000.0 * med / o.chain;
    const double cyc_per_hash = double(cyc) / o.chain;
    printf("\"%s\",chain,1,%d,%zu,%.5f,%.5f,%.5f,%.3f,%.0f,%.0f\n", prop.name, o.chain, ms.size(), med,
           *std::min_element(ms.begin(), ms.end()), *std::max_element(ms.begin(), ms.end()), us_per_hash,
           cyc_per_hash, cyc_per_hash / us_per_hash);
    fprintf(stderr, "chain of %d hashes in 1 thread: t_h = %.2f us (%.0f cycles, %.0f MHz), %zu runs\n", o.chain,
            us_per_hash, cyc_per_hash, cyc_per_hash / us_per_hash, ms.size());
  }

  // ---- width: one level of n independent hashes ----------------------------------------------------------------
  for (int lg = 0; lg <= o.max_log; lg++) {
    const uint32_t n = 1u << lg;
    const uint32_t blocks = (n + o.block - 1) / o.block;
    const int threads = (int)std::min<uint32_t>(n, (uint32_t)o.block);
    k_width<<<blocks, threads>>>(n, d_out);
    CK(cudaDeviceSynchronize());
    std::vector<fr_t> got(n);
    CK(cudaMemcpy(got.data(), d_out, sizeof(fr_t) * n, cudaMemcpyDeviceToHost));
    for (uint32_t i : {0u, n / 2, n - 1}) {
      if (!fr_eq(got[i], poseidon2_compress(seed(i), right_input()))) {
        fprintf(stderr, "MISMATCH: width n = %u, thread %u; no more numbers written\n", n, i);
        return 1;
      }
    }
    const auto ms = measure([&] { k_width<<<blocks, threads>>>(n, d_out); }, o);
    const double med = median(ms);
    printf("\"%s\",width,%u,1,%zu,%.5f,%.5f,%.5f,,,\n", prop.name, n, ms.size(), med,
           *std::min_element(ms.begin(), ms.end()), *std::max_element(ms.begin(), ms.end()));
    fprintf(stderr, "width n = %-7u %.4f ms (%zu runs)\n", n, med, ms.size());
  }
  CK(cudaFree(d_out));
  CK(cudaFree(d_cycles));
  return 0;
}
