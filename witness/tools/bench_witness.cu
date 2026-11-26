// Benchmark: per-stage timing (H2D, kernel, D2H) for each kernel variant and N.
// Synthetic accounts (no JSON parsing in the timed region). Pinned host memory, CUDA events.
// Output: CSV on stdout.
//
// usage: bench_witness [--runs R] [--min-log 10] [--max-log 16]
#include "witness.h"

#include <algorithm>
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <random>
#include <vector>

using namespace zkla;

#define CK(x)                                                                                                          \
  do {                                                                                                                 \
    cudaError_t e_ = (x);                                                                                              \
    if (e_ != cudaSuccess) {                                                                                           \
      std::fprintf(stderr, "CUDA %s at %d\n", cudaGetErrorString(e_), __LINE__);                                       \
      std::exit(1);                                                                                                    \
    }                                                                                                                  \
  } while (0)

static AccountsHost synth(int n)
{
  std::mt19937_64 rng(42);
  AccountsHost h;
  h.n = n;
  h.price = 2000000000ULL;
  h.block_number = 123;
  h.id.resize(n); h.collateral.resize(n); h.size_abs.resize(n); h.entry_price.resize(n); h.is_short.resize(n);
  for (int i = 0; i < n; ++i) {
    h.id[i] = uint64_t(i);
    h.collateral[i] = 100000000ULL + rng() % 900000000ULL;
    h.size_abs[i] = rng() % 3000000ULL;
    h.entry_price[i] = 1800000000ULL + rng() % 400000000ULL;
    h.is_short[i] = uint8_t(rng() & 1);
  }
  return h;
}

static double median(std::vector<double> v)
{
  std::sort(v.begin(), v.end());
  return v[v.size() / 2];
}

int main(int argc, char** argv)
{
  int runs = 50, min_log = 10, max_log = 16;
  for (int i = 1; i + 1 < argc; i += 2) {
    if (!std::strcmp(argv[i], "--runs")) runs = std::atoi(argv[i + 1]);
    else if (!std::strcmp(argv[i], "--min-log")) min_log = std::atoi(argv[i + 1]);
    else if (!std::strcmp(argv[i], "--max-log")) max_log = std::atoi(argv[i + 1]);
  }
  cudaDeviceProp prop;
  CK(cudaGetDeviceProperties(&prop, 0));
  std::fprintf(stderr, "device: %s, runs=%d (median reported)\n", prop.name, runs);
  std::printf("gpu,n,kernel,h2d_us,kernel_us,d2h_us,total_us,cpu_ref_us,kernel_GBps\n");

  cudaStream_t s;
  CK(cudaStreamCreate(&s));
  cudaEvent_t ev[4];
  for (auto& e : ev) CK(cudaEventCreate(&e));
  uint8_t root[32] = {0};

  for (int lg = min_log; lg <= max_log; ++lg) {
    const int n = 1 << lg;
    AccountsHost h = synth(n);
    const size_t u64b = size_t(n) * 8, in_bytes = 4 * u64b + n, out_bytes = witness_body_bytes(n);

    // Pinned SoA input + pinned output.
    uint8_t *h_in, *h_out, *d_in, *d_out;
    int* d_cnt;
    CK(cudaMallocHost(&h_in, in_bytes));
    CK(cudaMallocHost(&h_out, out_bytes));
    CK(cudaMalloc(&d_in, in_bytes));
    CK(cudaMalloc(&d_out, out_bytes));
    CK(cudaMalloc(&d_cnt, sizeof(int)));
    std::memcpy(h_in, h.id.data(), u64b);
    std::memcpy(h_in + u64b, h.collateral.data(), u64b);
    std::memcpy(h_in + 2 * u64b, h.size_abs.data(), u64b);
    std::memcpy(h_in + 3 * u64b, h.entry_price.data(), u64b);
    std::memcpy(h_in + 4 * u64b, h.is_short.data(), n);
    AccountsDev dv{n,
                   reinterpret_cast<uint64_t*>(d_in),
                   reinterpret_cast<uint64_t*>(d_in + u64b),
                   reinterpret_cast<uint64_t*>(d_in + 2 * u64b),
                   reinterpret_cast<uint64_t*>(d_in + 3 * u64b),
                   d_in + 4 * u64b};

    // CPU single-thread reference (sanity point only; the real baseline is member 6's OpenMP+AVX-512).
    std::vector<uint8_t> ref;
    std::vector<double> cpu_t;
    for (int r = 0; r < std::max(3, runs / 10); ++r) {
      auto t0 = std::chrono::steady_clock::now();
      gen_witness_cpu(h, root, ref);
      cpu_t.push_back(std::chrono::duration<double, std::micro>(std::chrono::steady_clock::now() - t0).count());
    }
    const double cpu_us = median(cpu_t);

    for (Kernel k : {Kernel::Naive, Kernel::Coalesced, Kernel::Staged}) {
      std::vector<double> th2d, tk, td2h;
      for (int r = 0; r < runs + 3; ++r) { // first 3 are warm-up
        CK(cudaEventRecord(ev[0], s));
        CK(cudaMemcpyAsync(d_in, h_in, in_bytes, cudaMemcpyHostToDevice, s));
        CK(cudaEventRecord(ev[1], s));
        gen_witness(dv, h.price, h.block_number, root, d_out, d_cnt, s, k);
        CK(cudaEventRecord(ev[2], s));
        CK(cudaMemcpyAsync(h_out, d_out, out_bytes, cudaMemcpyDeviceToHost, s));
        CK(cudaEventRecord(ev[3], s));
        CK(cudaEventSynchronize(ev[3]));
        if (r < 3) continue;
        float a, b, c;
        CK(cudaEventElapsedTime(&a, ev[0], ev[1]));
        CK(cudaEventElapsedTime(&b, ev[1], ev[2]));
        CK(cudaEventElapsedTime(&c, ev[2], ev[3]));
        th2d.push_back(1000.0 * a); tk.push_back(1000.0 * b); td2h.push_back(1000.0 * c);
      }
      if (std::memcmp(h_out, ref.data(), out_bytes) != 0) {
        std::fprintf(stderr, "MISMATCH n=%d kernel=%s\n", n, kernel_name(k));
        return 1;
      }
      const double a = median(th2d), b = median(tk), c = median(td2h);
      const double gbps = double(in_bytes + out_bytes) / (b * 1e3); // bytes / ns = GB/s
      std::printf("\"%s\",%d,%s,%.2f,%.2f,%.2f,%.2f,%.2f,%.1f\n", prop.name, n, kernel_name(k), a, b, c, a + b + c,
                  cpu_us, gbps);
    }
    cudaFreeHost(h_in); cudaFreeHost(h_out); cudaFree(d_in); cudaFree(d_out); cudaFree(d_cnt);
  }
  return 0;
}
