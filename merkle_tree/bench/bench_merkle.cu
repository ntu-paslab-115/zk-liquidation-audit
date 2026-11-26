// Benchmark of the GPU Merkle tree builders. Writes one CSV row per (variant, n).
//
// usage: bench_merkle [--log-min 10] [--log-max 16] [--reps 50] [--warmup 5] [--out file.csv]
//                     [--variants naive,naive_graph,fused,fused_strided] [--tiles 256] [--layout aos,soa]
//   variants: naive        1 leaf kernel + 1 kernel per level (merkle_naive.cu)
//             naive_graph  the same kernels recorded once into a CUDA Graph, 1 cudaGraphLaunch
//             fused        shared-memory subtree per block, compact threads (merkle_fused.cu)
//             fused_strided  fused with the divergent strided indexing (ablation of "compact")
//   --tiles applies to fused / fused_strided: one row per tile size (e.g. --tiles 32,64,128,256,512).
//   --layout: account layout the tree is built from. aos = Account array (build_merkle), soa = one
//             array per field, member 2's layout (build_merkle_soa; what the pipeline uses). One row per
//             layout. H2D copies the whole input in either layout (32 bytes / account AoS, 33 SoA).
//
// Method, per (variant, n):
//   - Input: n accounts in pinned host memory (AoS and SoA copies of the same accounts) (deterministic contents; Poseidon2 runs in constant
//     time, so the values do not affect the timing). Device buffers allocated once, outside timing.
//   - Correctness gate: before timing, the variant's whole tree must equal naive's; otherwise abort.
//   - `warmup` untimed runs, then `reps` timed runs. Each run, on one stream:
//       e0 -> cudaMemcpyAsync H2D accounts -> e1 -> build -> e2 -> cudaStreamSynchronize
//     h2d = e0..e1, kernel = e1..e2, total = e0..e2 (GPU timeline, cudaEvent), and wall = host
//     clock from before the copy to after the sync (includes the CPU cost of issuing launches).
//   - Reported: median of each, plus min / max of kernel.
//   - naive_graph: graph instantiation is done once before timing and reported as setup_ms.
//
// Record the environment of every run with tools/record_env.sh (scripts/run_bench.sh does both).
#include <algorithm>
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <vector>

#include "../src/merkle_internal.h"

#define CUDA_CHECK(x)                                                                    \
  do {                                                                                   \
    cudaError_t e_ = (x);                                                                \
    if (e_ != cudaSuccess) {                                                             \
      fprintf(stderr, "%s:%d: %s: %s\n", __FILE__, __LINE__, #x, cudaGetErrorString(e_)); \
      exit(1);                                                                           \
    }                                                                                    \
  } while (0)

namespace {

struct Args {
  int log_min = 10, log_max = 16, reps = 50, warmup = 5;
  std::string out;  // empty = stdout
  std::vector<std::string> variants = {"naive", "naive_graph", "fused", "fused_strided"};
  std::vector<uint32_t> tiles = {256};
  std::vector<std::string> layouts = {"aos", "soa"};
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
  fprintf(stderr, "bench_merkle: %s\nsee the top of bench/bench_merkle.cu for usage\n", msg);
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
    else if (k == "--reps") a.reps = atoi(v.c_str());
    else if (k == "--warmup") a.warmup = atoi(v.c_str());
    else if (k == "--out") a.out = v;
    else if (k == "--variants") a.variants = split(v);
    else if (k == "--layout") a.layouts = split(v);
    else if (k == "--tiles") {
      a.tiles.clear();
      for (auto& t : split(v)) a.tiles.push_back((uint32_t)atoi(t.c_str()));
    } else usage(("unknown option " + k).c_str());
  }
  if (a.log_min < 0 || a.log_max > 16 || a.log_min > a.log_max) usage("need 0 <= log-min <= log-max <= 16");
  if (a.reps < 1 || a.warmup < 0) usage("need reps >= 1, warmup >= 0");
  for (auto& v : a.variants)
    if (v != "naive" && v != "naive_graph" && v != "fused" && v != "fused_strided") usage(("unknown variant " + v).c_str());
  for (auto& l : a.layouts)
    if (l != "aos" && l != "soa") usage(("unknown layout " + l).c_str());
  for (uint32_t t : a.tiles)
    if (t < 2 || t > kMaxTile || (t & (t - 1))) usage("tiles must be powers of two in [2, 512]");
  return a;
}

// One benchmark configuration.
struct Config {
  std::string variant;  // name in the CSV
  MerkleOptions opt;
  bool graph = false;
};

uint32_t launches(const Config& c, uint32_t n) {
  if (c.graph) return 1;  // one cudaGraphLaunch (the graph holds log2(n) + 1 kernels)
  uint32_t lg = 0;
  while ((1u << lg) < n) lg++;
  if (c.opt.variant == MERKLE_NAIVE) return lg + 1;
  uint32_t per = 0;
  while ((1u << per) < c.opt.tile) per++;
  return lg == 0 ? 1 : (lg + per - 1) / per;
}

double median(std::vector<double> v) {
  std::sort(v.begin(), v.end());
  size_t m = v.size() / 2;
  return v.size() % 2 ? v[m] : (v[m - 1] + v[m]) / 2;
}

void fill_accounts(Account* a, uint32_t n) {
  uint64_t s = 0x243F6A8885A308D3ull;
  auto next = [&]() {  // splitmix64
    uint64_t z = (s += 0x9E3779B97F4A7C15ull);
    z = (z ^ (z >> 30)) * 0xBF58476D1CE4E5B9ull;
    z = (z ^ (z >> 27)) * 0x94D049BB133111EBull;
    return z ^ (z >> 31);
  };
  for (uint32_t i = 0; i < n; i++) a[i] = {next(), next(), next(), i, (uint32_t)(next() & 1)};
}

}  // namespace

int main(int argc, char** argv) {
  Args args = parse(argc, argv);

  std::vector<Config> configs;
  for (auto& v : args.variants) {
    if (v == "naive") configs.push_back({"naive", {MERKLE_NAIVE, 0, true}, false});
    if (v == "naive_graph") configs.push_back({"naive_graph", {MERKLE_NAIVE, 0, true}, true});
    if (v == "fused" || v == "fused_strided")
      for (uint32_t t : args.tiles) configs.push_back({v, {MERKLE_FUSED, t, v == "fused"}, false});
  }

  int dev;
  cudaDeviceProp prop;
  int rt;
  CUDA_CHECK(cudaGetDevice(&dev));
  CUDA_CHECK(cudaGetDeviceProperties(&prop, dev));
  CUDA_CHECK(cudaRuntimeGetVersion(&rt));

  FILE* out = args.out.empty() ? stdout : fopen(args.out.c_str(), "w");
  if (!out) usage(("cannot open " + args.out).c_str());
  fprintf(out,
          "gpu,cc,cuda_runtime,nvcc,variant,layout,tile,compact,n,launches,reps,warmup,setup_ms,"
          "h2d_ms_median,kernel_ms_median,total_ms_median,wall_ms_median,kernel_ms_min,kernel_ms_max\n");

  const uint32_t n_max = 1u << args.log_max;
  Account* h_acc;
  Account* d_acc;
  Fr *d_tree, *d_ref;
  CUDA_CHECK(cudaMallocHost(&h_acc, sizeof(Account) * n_max));  // pinned: full-speed, async H2D
  CUDA_CHECK(cudaMalloc(&d_acc, sizeof(Account) * n_max));
  // SoA copy: id, collateral, size_abs, entry_price (uint64 each), then is_short (uint8), contiguous.
  const size_t soa_bytes_max = (4 * sizeof(uint64_t) + 1) * (size_t)n_max;
  uint8_t *h_soa, *d_soa;
  CUDA_CHECK(cudaMallocHost(&h_soa, soa_bytes_max));
  CUDA_CHECK(cudaMalloc(&d_soa, soa_bytes_max));
  CUDA_CHECK(cudaMalloc(&d_tree, sizeof(Fr) * (2 * (size_t)n_max - 1)));
  CUDA_CHECK(cudaMalloc(&d_ref, sizeof(Fr) * (2 * (size_t)n_max - 1)));
  cudaStream_t s;
  cudaEvent_t e0, e1, e2;
  CUDA_CHECK(cudaStreamCreateWithFlags(&s, cudaStreamNonBlocking));
  CUDA_CHECK(cudaEventCreate(&e0));
  CUDA_CHECK(cudaEventCreate(&e1));
  CUDA_CHECK(cudaEventCreate(&e2));

  for (int lg = args.log_min; lg <= args.log_max; lg++) {
    const uint32_t n = 1u << lg;
    const size_t nodes = 2 * (size_t)n - 1;
    fill_accounts(h_acc, n);
    CUDA_CHECK(cudaMemcpy(d_acc, h_acc, sizeof(Account) * n, cudaMemcpyHostToDevice));
    uint64_t* hs = (uint64_t*)h_soa;
    for (uint32_t i = 0; i < n; i++) {
      hs[i] = h_acc[i].id;
      hs[n + i] = h_acc[i].collateral;
      hs[2 * (size_t)n + i] = h_acc[i].size_abs;
      hs[3 * (size_t)n + i] = h_acc[i].entry_price;
      ((uint8_t*)(hs + 4 * (size_t)n))[i] = (uint8_t)h_acc[i].is_short;
    }
    const size_t soa_bytes = (4 * sizeof(uint64_t) + 1) * (size_t)n;
    const uint64_t* ds = (const uint64_t*)d_soa;
    const MerkleAccountsSoA soa_view = {ds, ds + n, ds + 2 * (size_t)n, ds + 3 * (size_t)n,
                                        (const uint8_t*)(ds + 4 * (size_t)n)};
    CUDA_CHECK(cudaMemcpy(d_soa, h_soa, soa_bytes, cudaMemcpyHostToDevice));
    // Reference tree for the correctness gate.
    if (build_merkle_with(d_acc, n, d_ref, s, {MERKLE_NAIVE, 0, true}) != MERKLE_OK) usage("naive build failed");
    CUDA_CHECK(cudaStreamSynchronize(s));
    std::vector<Fr> ref(nodes), got(nodes);
    CUDA_CHECK(cudaMemcpy(ref.data(), d_ref, sizeof(Fr) * nodes, cudaMemcpyDeviceToHost));

    for (const std::string& layout : args.layouts)
    for (const Config& c : configs) {
      const bool soa = layout == "soa";
      const LeafSource src = soa ? leaves_soa(soa_view) : leaves_aos(d_acc);
      const void* h_in = soa ? (const void*)h_soa : (const void*)h_acc;
      void* d_in = soa ? (void*)d_soa : (void*)d_acc;
      const size_t in_bytes = soa ? soa_bytes : sizeof(Account) * n;
      cudaGraphExec_t exec = nullptr;
      double setup_ms = 0;
      if (c.graph) {
        auto t0 = std::chrono::steady_clock::now();
        CUDA_CHECK(merkle_naive_graph_create(src, n, d_tree, &exec));
        setup_ms = std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - t0).count();
      }
      auto build = [&]() {
        if (c.graph) {
          CUDA_CHECK(cudaGraphLaunch(exec, s));
        } else if (build_merkle_with(src, n, d_tree, s, c.opt) != MERKLE_OK) {
          usage("build failed");
        }
      };

      // Correctness gate.
      CUDA_CHECK(cudaMemsetAsync(d_tree, 0xff, sizeof(Fr) * nodes, s));
      build();
      CUDA_CHECK(cudaStreamSynchronize(s));
      CUDA_CHECK(cudaMemcpy(got.data(), d_tree, sizeof(Fr) * nodes, cudaMemcpyDeviceToHost));
      if (memcmp(got.data(), ref.data(), sizeof(Fr) * nodes) != 0) {
        fprintf(stderr, "bench_merkle: %s %s tile=%u n=%u differs from naive, aborting\n", c.variant.c_str(),
                layout.c_str(), c.opt.tile, n);
        return 1;
      }

      std::vector<double> h2d, kern, total, wall;
      for (int r = 0; r < args.warmup + args.reps; r++) {
        auto w0 = std::chrono::steady_clock::now();
        CUDA_CHECK(cudaEventRecord(e0, s));
        CUDA_CHECK(cudaMemcpyAsync(d_in, h_in, in_bytes, cudaMemcpyHostToDevice, s));
        CUDA_CHECK(cudaEventRecord(e1, s));
        build();
        CUDA_CHECK(cudaEventRecord(e2, s));
        CUDA_CHECK(cudaStreamSynchronize(s));
        auto w1 = std::chrono::steady_clock::now();
        if (r < args.warmup) continue;
        float a, b, t;
        CUDA_CHECK(cudaEventElapsedTime(&a, e0, e1));
        CUDA_CHECK(cudaEventElapsedTime(&b, e1, e2));
        CUDA_CHECK(cudaEventElapsedTime(&t, e0, e2));
        h2d.push_back(a);
        kern.push_back(b);
        total.push_back(t);
        wall.push_back(std::chrono::duration<double, std::milli>(w1 - w0).count());
      }
      if (exec) CUDA_CHECK(cudaGraphExecDestroy(exec));

      const bool fused = c.opt.variant == MERKLE_FUSED;
      fprintf(out, "\"%s\",%d.%d,%d,%d.%d,%s,%s,%s,%s,%u,%u,%d,%d,%.4f,%.5f,%.5f,%.5f,%.5f,%.5f,%.5f\n", prop.name,
              prop.major, prop.minor, rt, __CUDACC_VER_MAJOR__, __CUDACC_VER_MINOR__, c.variant.c_str(), layout.c_str(),
              fused ? std::to_string(c.opt.tile).c_str() : "", fused ? (c.opt.compact ? "1" : "0") : "", n,
              launches(c, n), args.reps, args.warmup, setup_ms, median(h2d), median(kern), median(total), median(wall),
              *std::min_element(kern.begin(), kern.end()), *std::max_element(kern.begin(), kern.end()));
      fflush(out);
    }
  }
  if (out != stdout) fclose(out);
  cudaFreeHost(h_acc);
  cudaFreeHost(h_soa);
  cudaFree(d_soa);
  cudaFree(d_acc);
  cudaFree(d_tree);
  cudaFree(d_ref);
  return 0;
}
