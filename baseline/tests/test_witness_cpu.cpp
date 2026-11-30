// Tests of the CPU baseline witness generation (member 6).
//
//   1. health check vs the spec examples, the margin = 0 boundary, and member 2's is_healthy
//      (witness/src/margin.cuh) on 2,000,000 random accounts with mixed magnitudes
//   2. header vs member 2's witness_header
//   3. body for the spec's accounts files (n = 2, 4, 1024), root from the CPU Merkle tree:
//      vs member 2's CPU reference gen_witness_cpu and, if a GPU is visible, its GPU gen_witness
//   4. body for random accounts, n = 1, 3, 1000, 2^10 .. 2^18, scalar and omp (1, 3, all threads)
//
// usage: test_witness_cpu <test_vectors_dir> <example.json>      exit code 0 = all passed
#include <cuda_runtime_api.h>
#include <omp.h>

#include <algorithm>
#include <cstdio>
#include <cstring>
#include <exception>
#include <random>
#include <string>
#include <vector>

#include "cpu_baseline.h"
#include "margin.cuh"  // witness/src: member 2's health check (host-compatible header)
#include "witness.h"

using zkla::cpu::WitnessVariant;

namespace {

int g_fail = 0;

void check(bool ok, const std::string& what) {
  if (!ok) {
    g_fail++;
    if (g_fail <= 20) fprintf(stderr, "FAIL: %s\n", what.c_str());
  }
}

zkla::cpu::AccountsView view(const zkla::AccountsHost& h) {
  return {h.id.data(), h.collateral.data(), h.size_abs.data(), h.entry_price.data(), h.is_short.data()};
}

std::string hex32(const uint8_t b[32]) {
  std::string s;
  char t[3];
  for (int i = 0; i < 32; i++) {
    snprintf(t, sizeof t, "%02x", b[i]);
    s += t;
  }
  return s;
}

bool have_gpu() {
  int d = 0;
  if (cudaGetDeviceCount(&d) != cudaSuccess || d == 0) {
    cudaGetLastError();
    return false;
  }
  return true;
}

// Member 2's GPU witness (default kernel) for the same accounts, copied back to the host.
std::vector<uint8_t> gpu_body(const zkla::AccountsHost& h, const uint8_t* root) {
  const size_t bytes = zkla::witness_body_bytes(h.n);
  std::vector<uint8_t> out(bytes);
  uint8_t* d_body = nullptr;
  int* d_bad = nullptr;
  cudaStream_t s;
  cudaStreamCreate(&s);
  cudaMalloc((void**)&d_body, bytes);
  cudaMalloc((void**)&d_bad, sizeof(int));
  {
    zkla::DeviceAccounts d(h, s);
    zkla::gen_witness(d.view(), h.price, h.block_number, root, d_body, d_bad, s);
    cudaMemcpyAsync(out.data(), d_body, bytes, cudaMemcpyDeviceToHost, s);
    cudaStreamSynchronize(s);
  }
  cudaFree(d_body);
  cudaFree(d_bad);
  cudaStreamDestroy(s);
  return out;
}

// Compare our body (every variant / thread count) with member 2's CPU reference, and with the GPU.
void compare_bodies(const zkla::AccountsHost& h, const uint8_t* root, bool gpu, const std::string& label) {
  std::vector<uint8_t> ref;
  const int ref_bad = zkla::gen_witness_cpu(h, root, ref);
  const size_t bytes = zkla::cpu::witness_body_bytes_cpu(h.n);
  check(ref.size() == bytes, label + ": body size");
  std::vector<uint8_t> body(bytes);

  const int max_threads = omp_get_max_threads();
  struct Run {
    WitnessVariant v;
    int threads;
  };
  const Run runs[] = {{WitnessVariant::Scalar, 1}, {WitnessVariant::Omp, 1}, {WitnessVariant::Omp, 3},
                      {WitnessVariant::Omp, max_threads}};
  for (const Run& r : runs) {
    omp_set_num_threads(r.threads);
    std::fill(body.begin(), body.end(), 0xAB);  // every byte must be written
    const long long bad =
        zkla::cpu::build_witness_cpu(view(h), h.n, h.price, h.block_number, root, body.data(), r.v);
    const std::string what = label + " " + zkla::cpu::witness_variant_name(r.v) + "(" + std::to_string(r.threads) + ")";
    check(bad == ref_bad, what + ": unhealthy " + std::to_string(bad) + " vs member 2's " + std::to_string(ref_bad));
    check(std::memcmp(body.data(), ref.data(), bytes) == 0, what + ": body differs from member 2's CPU reference");
  }
  omp_set_num_threads(max_threads);
  if (gpu) check(gpu_body(h, root) == ref, label + ": member 2's GPU body differs from its CPU reference");
}

void test_health() {
  using zkla::cpu::is_healthy_cpu;
  // zk_interface.json unhealthy_example
  check(!is_healthy_cpu(1, 1500000, 0, 1950000000, 2000000000), "spec unhealthy_example");
  // the two accounts of account_vectors (both healthy) and a zero account
  check(is_healthy_cpu(500000000, 1500000, 0, 1950000000, 2000000000), "account 0 (long)");
  check(is_healthy_cpu(200000000, 800000, 1, 2010000000, 2000000000), "account 1 (short)");
  check(is_healthy_cpu(0, 0, 0, 0, 2000000000), "zero account");
  // margin exactly 0: collateral 1 USDC, 20 ETH at price = entry = 1 -> L = R = 10^16
  check(is_healthy_cpu(1000000, 20000000, 0, 1000000, 1000000), "margin = 0 is healthy");
  check(!is_healthy_cpu(999999, 20000000, 0, 1000000, 1000000), "margin < 0 is unhealthy");
  check(is_healthy_cpu(1000000, 20000000, 1, 1000000, 1000000), "margin = 0 is healthy (short)");

  // vs member 2, random fields with random bit lengths (so all magnitudes meet each other)
  std::mt19937_64 rng(7);
  auto field = [&]() {
    const int bits = int(rng() % 65);
    return bits == 0 ? 0 : rng() >> (64 - bits);
  };
  int bad = 0;
  const int cases = 2000000;
  for (int i = 0; i < cases; i++) {
    const uint64_t c = field(), s = field(), e = field(), p = field();
    const uint8_t sh = uint8_t(rng() & 1);
    if (is_healthy_cpu(c, s, sh, e, p) != zkla::is_healthy(c, s, sh, e, p) && bad++ < 5)
      check(false, "health differs from member 2: collateral " + std::to_string(c) + " size " + std::to_string(s) +
                       " short " + std::to_string(sh) + " entry " + std::to_string(e) + " price " + std::to_string(p));
  }
  if (bad > 5) check(false, "health: " + std::to_string(bad) + " differences in total");
  printf("health: spec examples, margin = 0 boundary, %d random cases vs member 2\n", cases);
}

void test_header() {
  for (size_t n : {1u, 2u, 4u, 1024u, 65536u, 1u << 24}) {
    uint8_t a[12], b[12];
    zkla::cpu::witness_header_cpu(n, a);
    zkla::witness_header(int(n), b);
    check(std::memcmp(a, b, 12) == 0, "header n = " + std::to_string(n));
  }
  printf("header: n = 1 .. 2^24\n");
}

void test_files(const std::string& dir, const std::string& example, bool gpu) {
  struct File {
    std::string path;
    const char* root;  // expected root (zk_interface.json account_vectors / member 1 and 2's READMEs)
  };
  const File files[] = {
      {dir + "/accounts_example.json", "0a2d94950c90112059534f47f6bb679c482f7bb074b4d740adcc7e64c7b8be99"},
      {dir + "/accounts_example_n4.json", "12fa8073344c63786a330216250e0daecc1d6ed6ce958e646fe756a1b331ec6e"},
      {example, "2f535ee3beb80bfff451488737d36a424af3b9ceb2255fa6b802b2fe3c7f6688"},
  };
  for (const File& f : files) {
    zkla::AccountsHost h = zkla::load_accounts(f.path);
    std::vector<zkla::cpu::Fr> tree(2 * size_t(h.n) - 1);
    zkla::cpu::build_merkle_cpu(view(h), uint32_t(h.n), tree.data(), zkla::cpu::MerkleVariant::Omp);
    uint8_t root[32];
    zkla::cpu::fr_to_be32(tree.back(), root);
    check(hex32(root) == f.root, f.path + ": CPU root " + hex32(root));
    compare_bodies(h, root, gpu, f.path);
  }
  // no root -> zeros, as member 2's
  zkla::AccountsHost h = zkla::load_accounts(dir + "/accounts_example_n4.json");
  compare_bodies(h, nullptr, false, "n4 without root");
  printf("files: n = 2, 4, 1024 (roots from the CPU Merkle tree)%s\n", gpu ? ", also vs member 2's GPU" : "");
}

zkla::AccountsHost random_accounts(int n, uint64_t seed) {
  std::mt19937_64 rng(seed);
  zkla::AccountsHost h;
  h.n = n;
  h.price = 2000000000ull;
  h.block_number = 123456;
  h.id.resize(n);
  h.collateral.resize(n);
  h.size_abs.resize(n);
  h.entry_price.resize(n);
  h.is_short.resize(n);
  for (int i = 0; i < n; i++) {  // realistic ranges (some accounts unhealthy) mixed with full 64-bit values
    const bool wide = (rng() & 7) == 0;
    h.id[i] = uint64_t(i);
    h.collateral[i] = wide ? rng() : rng() % 1000000000ull;
    h.size_abs[i] = wide ? rng() : rng() % 5000000ull;
    h.entry_price[i] = wide ? rng() : 1500000000ull + rng() % 1000000000ull;
    h.is_short[i] = uint8_t(rng() & 1);
  }
  return h;
}

void test_random(bool gpu) {
  uint8_t root[32];
  for (int i = 0; i < 32; i++) root[i] = uint8_t(17 * i + 3);
  std::vector<int> sizes = {1, 3, 1000};
  for (int lg = 10; lg <= 18; lg++) sizes.push_back(1 << lg);
  for (int n : sizes) compare_bodies(random_accounts(n, 1000 + n), root, gpu && n >= 1000, "random n = " + std::to_string(n));
  printf("random: n = 1, 3, 1000, 2^10 .. 2^18, scalar and omp (1, 3, %d threads)\n", omp_get_max_threads());
}

}  // namespace

int main(int argc, char** argv) {
  if (argc != 3) {
    fprintf(stderr, "usage: %s <test_vectors_dir> <example.json>\n", argv[0]);
    return 2;
  }
  const bool gpu = have_gpu();
  try {
    test_health();
    test_header();
    test_files(argv[1], argv[2], gpu);
    test_random(gpu);
  } catch (const std::exception& e) {
    check(false, std::string("exception: ") + e.what());
  }
  {  // argument checks
    zkla::cpu::AccountsView v{};
    uint8_t b[256];
    check(zkla::cpu::build_witness_cpu(v, 1, 0, 0, nullptr, b, WitnessVariant::Scalar) == -1, "null arrays");
  }
  if (!gpu) printf("GPU comparisons SKIPPED (no CUDA device)\n");
  if (g_fail) {
    printf("FAILED: %d checks\n", g_fail);
    return 1;
  }
  printf("ALL PASS\n");
  return 0;
}
