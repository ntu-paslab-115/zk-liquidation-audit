// Test the module against interfaces/zk_interface.json (hash, pack, every tree level) and its API.
//
// Currently:
//   1. Montgomery-form round keys in __constant__ == to_mont(standard-form keys from the json)
//   2. permutation_vectors: poseidon2_permute on CPU and GPU
//   3. compress_vectors:    poseidon2_compress on CPU and GPU
//   4. account_vectors:     merkle_load_accounts (io.cpp) on each source file + pack on CPU and GPU
//   5. example.json padding (n = 1024, 2 listed) and io validation of bad inputs
//   6. build_merkle (default variant): every level + root of account_vectors (n = 2, 4) vs zk_interface.json;
//      example.json (n = 1024) GPU vs CPU build of the same code
//   7. build_merkle_host (root + tree) vs spec vectors; argument checks of both entry points
//   8. every builder variant (naive, naive + CUDA Graph, fused for every tile size, compact and
//      strided), with AoS and SoA input (build_merkle / build_merkle_soa): every level vs
//      account_vectors, and every node vs naive (AoS) for n = 2^0 .. 2^16
// Exit code 0 = all passed.
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <vector>

#include "merkle.h"
#include "pack.cuh"
#include "poseidon2.cuh"
#include "test_vectors.h"
#include "../src/merkle_internal.h"

#define CUDA_CHECK(x)                                                                    \
  do {                                                                                   \
    cudaError_t e_ = (x);                                                                \
    if (e_ != cudaSuccess) {                                                             \
      fprintf(stderr, "%s:%d: %s: %s\n", __FILE__, __LINE__, #x, cudaGetErrorString(e_)); \
      exit(1);                                                                           \
    }                                                                                    \
  } while (0)

static int g_fail = 0, g_checks = 0;

static void check(const char* what, int i, const uint64_t got[4], const uint64_t want[4]) {
  g_checks++;
  if (memcmp(got, want, 4 * sizeof(uint64_t)) == 0) return;
  g_fail++;
  fprintf(stderr, "FAIL %s [%d]\n  got  %016llx%016llx%016llx%016llx\n  want %016llx%016llx%016llx%016llx\n",
          what, i, (unsigned long long)got[3], (unsigned long long)got[2], (unsigned long long)got[1],
          (unsigned long long)got[0], (unsigned long long)want[3], (unsigned long long)want[2],
          (unsigned long long)want[1], (unsigned long long)want[0]);
}

// ---- hash wrappers in hand-off layout (standard form in, standard form out) --------------------
__host__ __device__ void permute_std(const uint64_t in0[4], const uint64_t in1[4], uint64_t out0[4], uint64_t out1[4]) {
  fr_t x0 = fr_to_mont(fr_from_u64x4(in0)), x1 = fr_to_mont(fr_from_u64x4(in1));
  poseidon2_permute(x0, x1);
  fr_to_u64x4(fr_from_mont(x0), out0);
  fr_to_u64x4(fr_from_mont(x1), out1);
}

__host__ __device__ void compress_std(const uint64_t l[4], const uint64_t r[4], uint64_t out[4]) {
  fr_t y = poseidon2_compress(fr_to_mont(fr_from_u64x4(l)), fr_to_mont(fr_from_u64x4(r)));
  fr_to_u64x4(fr_from_mont(y), out);
}

struct PermOut { uint64_t out0[4], out1[4]; };
struct HashOut { uint64_t out[4]; };

__global__ void k_permute(const PermVec* v, PermOut* o, int n) {
  int i = blockIdx.x * blockDim.x + threadIdx.x;
  if (i < n) permute_std(v[i].in0, v[i].in1, o[i].out0, o[i].out1);
}

__global__ void k_compress(const CompressVec* v, HashOut* o, int n) {
  int i = blockIdx.x * blockDim.x + threadIdx.x;
  if (i < n) compress_std(v[i].left, v[i].right, o[i].out);
}

// Copy `n` items to the GPU, run `kernel`, copy the results back.
template <typename In, typename Out, typename K>
static void run_on_gpu(K kernel, const In* in, Out* out, int n) {
  In* d_in;
  Out* d_out;
  CUDA_CHECK(cudaMalloc(&d_in, sizeof(In) * n));
  CUDA_CHECK(cudaMalloc(&d_out, sizeof(Out) * n));
  CUDA_CHECK(cudaMemcpy(d_in, in, sizeof(In) * n, cudaMemcpyHostToDevice));
  CUDA_CHECK(cudaMemset(d_out, 0, sizeof(Out) * n));
  kernel<<<(n + 127) / 128, 128>>>(d_in, d_out, n);
  CUDA_CHECK(cudaGetLastError());
  CUDA_CHECK(cudaMemcpy(out, d_out, sizeof(Out) * n, cudaMemcpyDeviceToHost));
  cudaFree(d_in);
  cudaFree(d_out);
}

static void test_round_keys() {
  // Device copy == host copy (both from the generated macros) ...
  fr_t d_full[POSEIDON2_FULL_ROUNDS][2], d_part[POSEIDON2_PARTIAL_ROUNDS];
  CUDA_CHECK(cudaMemcpyFromSymbol(d_full, POSEIDON2_D_RC_FULL, sizeof(d_full)));
  CUDA_CHECK(cudaMemcpyFromSymbol(d_part, POSEIDON2_D_RC_PARTIAL, sizeof(d_part)));
  uint64_t got[4], want[4];
  // ... and == to_mont(standard-form keys), computed with fr.cuh.
  for (int r = 0; r < POSEIDON2_FULL_ROUNDS; r++)
    for (int k = 0; k < 2; k++) {
      fr_to_u64x4(fr_to_mont(fr_from_u64x4(POSEIDON2_RC_FULL[r][k])), want);
      fr_to_u64x4(POSEIDON2_H_RC_FULL[r][k], got);
      check("rc_full host", r, got, want);
      fr_to_u64x4(d_full[r][k], got);
      check("rc_full device", r, got, want);
    }
  for (int r = 0; r < POSEIDON2_PARTIAL_ROUNDS; r++) {
    fr_to_u64x4(fr_to_mont(fr_from_u64x4(POSEIDON2_RC_PARTIAL[r])), want);
    fr_to_u64x4(POSEIDON2_H_RC_PARTIAL[r], got);
    check("rc_partial host", r, got, want);
    fr_to_u64x4(d_part[r], got);
    check("rc_partial device", r, got, want);
  }
}

static void test_permutation() {
  PermOut out[NUM_PERM_VECS];
  for (int i = 0; i < NUM_PERM_VECS; i++) {
    permute_std(PERM_VECS[i].in0, PERM_VECS[i].in1, out[i].out0, out[i].out1);
    check("permutation cpu out0", i, out[i].out0, PERM_VECS[i].out0);
    check("permutation cpu out1", i, out[i].out1, PERM_VECS[i].out1);
  }
  run_on_gpu(k_permute, PERM_VECS, out, NUM_PERM_VECS);
  for (int i = 0; i < NUM_PERM_VECS; i++) {
    check("permutation gpu out0", i, out[i].out0, PERM_VECS[i].out0);
    check("permutation gpu out1", i, out[i].out1, PERM_VECS[i].out1);
  }
}

static void test_compress() {
  HashOut out[NUM_COMPRESS_VECS];
  for (int i = 0; i < NUM_COMPRESS_VECS; i++) {
    compress_std(COMPRESS_VECS[i].left, COMPRESS_VECS[i].right, out[i].out);
    check("compress cpu", i, out[i].out, COMPRESS_VECS[i].out);
  }
  run_on_gpu(k_compress, COMPRESS_VECS, out, NUM_COMPRESS_VECS);
  for (int i = 0; i < NUM_COMPRESS_VECS; i++) check("compress gpu", i, out[i].out, COMPRESS_VECS[i].out);
}

// ---- io.cpp + pack -----------------------------------------------------------------------------
static void check_u64(const char* what, int i, uint64_t got, uint64_t want) {
  g_checks++;
  if (got == want) return;
  g_fail++;
  fprintf(stderr, "FAIL %s [%d]: got %llu want %llu\n", what, i, (unsigned long long)got, (unsigned long long)want);
}

__global__ void k_pack(const Account* a, HashOut* o, uint32_t n) {
  uint32_t i = blockIdx.x * blockDim.x + threadIdx.x;
  if (i < n) fr_to_u64x4(account_pack(a[i]), o[i].out);
}

// For each account vector: load its source accounts file with merkle_load_accounts, compare every
// (padded) account field and the pack (CPU and GPU) with zk_interface.json.
static void test_accounts_and_pack() {
  for (int v = 0; v < NUM_ACCOUNT_VECS; v++) {
    const AccountVec& av = ACCOUNT_VECS[v];
    std::string path = std::string(ZKLA_TEST_VECTOR_DIR) + "/" + av.source;
    Account* acc = nullptr;
    uint32_t n = 0;
    char err[256];
    int rc = merkle_load_accounts(path.c_str(), &acc, &n, err, sizeof err);
    g_checks++;
    if (rc != MERKLE_OK) {
      g_fail++;
      fprintf(stderr, "FAIL load %s: %s\n", path.c_str(), err);
      continue;
    }
    check_u64("n", v, n, av.n);
    if (n != av.n) {
      free(acc);
      continue;
    }

    std::vector<HashOut> gpu(n);
    run_on_gpu(k_pack, acc, gpu.data(), (int)n);
    for (uint32_t i = 0; i < n; i++) {
      const AccountVecEntry& e = av.accounts[i];
      check_u64("collateral", i, acc[i].collateral, e.collateral);
      check_u64("size_abs", i, acc[i].size_abs, e.size_abs);
      check_u64("entry_price", i, acc[i].entry_price, e.entry_price);
      check_u64("id", i, acc[i].id, e.id);
      check_u64("is_short", i, acc[i].is_short, e.is_short);
      uint64_t p[4];
      fr_to_u64x4(account_pack(acc[i]), p);
      check("pack cpu", i, p, e.pack);
      check("pack gpu", i, gpu[i].out, e.pack);
    }
    free(acc);
  }
}

// example.json: n = 1024 but only 2 accounts listed -> 1022 padded zero accounts with id = index.
static void test_padding_example_json() {
  Account* acc = nullptr;
  uint32_t n = 0;
  char err[256];
  int rc = merkle_load_accounts(ZKLA_EXAMPLE_JSON, &acc, &n, err, sizeof err);
  g_checks++;
  if (rc != MERKLE_OK) {
    g_fail++;
    fprintf(stderr, "FAIL load example.json: %s\n", err);
    return;
  }
  check_u64("example n", 0, n, 1024);
  check_u64("example[1].is_short", 1, acc[1].is_short, 1);
  check_u64("example[1].size_abs", 1, acc[1].size_abs, 800000);
  int bad = 0;
  for (uint32_t i = 2; i < n; i++)
    bad += acc[i].id != i || acc[i].collateral || acc[i].size_abs || acc[i].entry_price || acc[i].is_short;
  check_u64("example padded accounts not (0,0,0,id=i,0)", 0, bad, 0);
  free(acc);
}

// Inputs that must be rejected (or accepted) by merkle_parse_accounts.
static void test_io_validation() {
  const std::string head = "{\"version\":1,\"n\":4,\"accounts\":[";
  auto one = [](const char* id, const char* col, const char* size, const char* ep) {
    return std::string("{\"id\":") + id + ",\"collateral\":\"" + col + "\",\"size\":\"" + size +
           "\",\"entry_price\":\"" + ep + "\"}";
  };
  struct Case {
    const char* name;
    std::string json;
    int want;
  };
  const Case cases[] = {
      {"minimal ok", head + one("0", "1", "2", "3") + "]}", MERKLE_OK},
      {"out of order + gap ok", head + one("3", "1", "2", "3") + "," + one("1", "1", "2", "3") + "]}", MERKLE_OK},
      {"max values ok", head + one("0", "18446744073709551615", "-18446744073709551615", "18446744073709551615") + "]}",
       MERKLE_OK},
      {"collateral = 2^64", head + one("0", "18446744073709551616", "0", "0") + "]}", MERKLE_ERR_INVALID},
      {"|size| = 2^64", head + one("0", "0", "-18446744073709551616", "0") + "]}", MERKLE_ERR_INVALID},
      {"negative collateral", head + one("0", "-1", "0", "0") + "]}", MERKLE_ERR_INVALID},
      {"size with +", head + one("0", "0", "+5", "0") + "]}", MERKLE_ERR_INVALID},
      {"amount as JSON number", "{\"version\":1,\"n\":2,\"accounts\":[{\"id\":0,\"collateral\":5,\"size\":\"0\",\"entry_price\":\"0\"}]}",
       MERKLE_ERR_INVALID},
      {"empty amount", head + one("0", "", "0", "0") + "]}", MERKLE_ERR_INVALID},
      {"id >= n", head + one("4", "0", "0", "0") + "]}", MERKLE_ERR_INVALID},
      {"duplicate id", head + one("1", "0", "0", "0") + "," + one("1", "0", "0", "0") + "]}", MERKLE_ERR_INVALID},
      {"id not integer", head + one("1.0", "0", "0", "0") + "]}", MERKLE_ERR_INVALID},
      {"n not power of two", "{\"version\":1,\"n\":6,\"accounts\":[]}", MERKLE_ERR_INVALID},
      {"n = 0", "{\"version\":1,\"n\":0,\"accounts\":[]}", MERKLE_ERR_INVALID},
      {"n > 2^16", "{\"version\":1,\"n\":131072,\"accounts\":[]}", MERKLE_ERR_INVALID},
      {"n = 2^16 ok", "{\"version\":1,\"n\":65536,\"accounts\":[]}", MERKLE_OK},
      {"wrong version", "{\"version\":2,\"n\":4,\"accounts\":[]}", MERKLE_ERR_INVALID},
      {"missing field", "{\"version\":1,\"n\":4,\"accounts\":[{\"id\":0,\"collateral\":\"1\",\"size\":\"1\"}]}",
       MERKLE_ERR_INVALID},
      {"missing n", "{\"version\":1,\"accounts\":[]}", MERKLE_ERR_INVALID},
      {"trailing comma", head + one("0", "0", "0", "0") + ",]}", MERKLE_ERR_PARSE},
      {"trailing garbage", "{\"version\":1,\"n\":4,\"accounts\":[]} x", MERKLE_ERR_PARSE},
      {"truncated", head + one("0", "0", "0", "0"), MERKLE_ERR_PARSE},
      {"empty input", "", MERKLE_ERR_PARSE},
  };
  for (const Case& c : cases) {
    Account* acc = nullptr;
    uint32_t n = 0;
    char err[256];
    int rc = merkle_parse_accounts(c.json.data(), c.json.size(), &acc, &n, err, sizeof err);
    g_checks++;
    if (rc != c.want) {
      g_fail++;
      fprintf(stderr, "FAIL io case \"%s\": rc %d want %d (%s)\n", c.name, rc, c.want, err);
    }
    free(acc);
  }
  // "-0" is size 0 and not short; out-of-order accounts land at index = id.
  std::string j = head + one("3", "7", "-0", "9") + "," + one("1", "5", "-6", "8") + "]}";
  Account* acc = nullptr;
  uint32_t n = 0;
  if (merkle_parse_accounts(j.data(), j.size(), &acc, &n, nullptr, 0) == MERKLE_OK) {
    check_u64("-0 is_short", 3, acc[3].is_short, 0);
    check_u64("placed by id", 3, acc[3].collateral, 7);
    check_u64("placed by id", 1, acc[1].size_abs, 6);
    check_u64("placed by id is_short", 1, acc[1].is_short, 1);
    check_u64("padded id", 2, acc[2].id, 2);
    free(acc);
  } else {
    g_checks++;
    g_fail++;
    fprintf(stderr, "FAIL io placement case did not parse\n");
  }
}

// ---- tree builders -----------------------------------------------------------------------------
// Which builder gpu_tree runs: the public build_merkle (default options), explicit options, or the
// naive CUDA Graph comparison version.
struct Builder {
  const char* name;
  enum { API, OPTIONS, GRAPH } kind;
  MerkleOptions opt;
};
static const Builder kApi = {"build_merkle", Builder::API, {}};

// Build the tree of `n` host accounts on a non-default stream, the way the pipeline calls it (async
// copies on the same stream, one sync at the end); returns the 2n-1 nodes.
// Device copy of the accounts in SoA layout (member 2's): one allocation, five arrays.
struct DeviceSoA {
  void* buf = nullptr;
  MerkleAccountsSoA view = {};
};
static DeviceSoA upload_soa(const Account* acc, uint32_t n, cudaStream_t s) {
  std::vector<uint64_t> u64(4 * (size_t)n);  // id, collateral, size_abs, entry_price
  std::vector<uint8_t> u8(n);
  for (uint32_t i = 0; i < n; i++) {
    u64[i] = acc[i].id;
    u64[n + i] = acc[i].collateral;
    u64[2 * (size_t)n + i] = acc[i].size_abs;
    u64[3 * (size_t)n + i] = acc[i].entry_price;
    u8[i] = (uint8_t)acc[i].is_short;
  }
  DeviceSoA d;
  CUDA_CHECK(cudaMalloc(&d.buf, sizeof(uint64_t) * u64.size() + n));
  uint64_t* p = (uint64_t*)d.buf;
  d.view = {p, p + n, p + 2 * (size_t)n, p + 3 * (size_t)n, (const uint8_t*)(p + 4 * (size_t)n)};
  CUDA_CHECK(cudaMemcpyAsync(p, u64.data(), sizeof(uint64_t) * u64.size(), cudaMemcpyHostToDevice, s));
  CUDA_CHECK(cudaMemcpyAsync(p + 4 * (size_t)n, u8.data(), n, cudaMemcpyHostToDevice, s));
  CUDA_CHECK(cudaStreamSynchronize(s));  // u64 / u8 are freed on return
  return d;
}

// Build the tree of `n` host accounts on a non-default stream, the way the pipeline calls it (async
// copies on the same stream, one sync at the end); returns the 2n-1 nodes. soa = true uploads the
// accounts in member 2's SoA layout and builds from that (build_merkle_soa for the API builder).
static std::vector<Fr> gpu_tree(const Account* acc, uint32_t n, const Builder& b = kApi, bool soa = false) {
  Account* d_acc = nullptr;
  DeviceSoA d_soa;
  Fr* d_tree;
  cudaStream_t s;
  std::vector<Fr> tree(2 * (size_t)n - 1);
  CUDA_CHECK(cudaStreamCreate(&s));
  CUDA_CHECK(cudaMalloc(&d_tree, sizeof(Fr) * tree.size()));
  CUDA_CHECK(cudaMemsetAsync(d_tree, 0xff, sizeof(Fr) * tree.size(), s));  // garbage, so unwritten nodes show up
  LeafSource src;
  if (soa) {
    d_soa = upload_soa(acc, n, s);
    src = leaves_soa(d_soa.view);
  } else {
    CUDA_CHECK(cudaMalloc(&d_acc, sizeof(Account) * n));
    CUDA_CHECK(cudaMemcpyAsync(d_acc, acc, sizeof(Account) * n, cudaMemcpyHostToDevice, s));
    src = leaves_aos(d_acc);
  }
  int rc = MERKLE_OK;
  cudaGraphExec_t exec = nullptr;
  if (b.kind == Builder::API) rc = soa ? build_merkle_soa(&d_soa.view, n, d_tree, s) : build_merkle(d_acc, n, d_tree, s);
  if (b.kind == Builder::OPTIONS) rc = build_merkle_with(src, n, d_tree, s, b.opt);
  if (b.kind == Builder::GRAPH) {
    rc = merkle_naive_graph_create(src, n, d_tree, &exec) == cudaSuccess ? MERKLE_OK : MERKLE_ERR_CUDA;
    if (rc == MERKLE_OK) CUDA_CHECK(cudaGraphLaunch(exec, s));
  }
  g_checks++;
  if (rc != MERKLE_OK) {
    g_fail++;
    fprintf(stderr, "FAIL %s%s n=%u returned %d\n", b.name, soa ? " (soa)" : "", n, rc);
  }
  CUDA_CHECK(cudaMemcpyAsync(tree.data(), d_tree, sizeof(Fr) * tree.size(), cudaMemcpyDeviceToHost, s));
  CUDA_CHECK(cudaStreamSynchronize(s));
  if (exec) cudaGraphExecDestroy(exec);
  cudaFree(d_acc);
  cudaFree(d_soa.buf);
  cudaFree(d_tree);
  cudaStreamDestroy(s);
  return tree;
}

// Same tree on the CPU with the same hash code: only an indexing / launch cross-check for sizes
// without spec vectors, not an independent reference (that is member 6's Python implementation).
static std::vector<Fr> cpu_tree(const Account* acc, uint32_t n) {
  std::vector<Fr> tree(2 * (size_t)n - 1);
  for (uint32_t i = 0; i < n; i++)
    fr_to_u64x4(fr_from_mont(poseidon2_compress(fr_to_mont(account_pack(acc[i])), fr_zero())), tree[i].limb);
  size_t child = 0;
  for (uint32_t w = n; w > 1; w /= 2) {
    size_t parent = child + w;
    for (uint32_t i = 0; i < w / 2; i++) {
      fr_t l = fr_to_mont(fr_from_u64x4(tree[child + 2 * i].limb));
      fr_t r = fr_to_mont(fr_from_u64x4(tree[child + 2 * i + 1].limb));
      fr_to_u64x4(fr_from_mont(poseidon2_compress(l, r)), tree[parent + i].limb);
    }
    child = parent;
  }
  return tree;
}

// Compare every node, labelled "level l node i".
static void check_tree(const char* what, uint32_t n, const std::vector<Fr>& got, const uint64_t (*want)[4]) {
  size_t off = 0;
  int level = 0;
  for (uint32_t w = n; w >= 1; w /= 2, level++) {
    for (uint32_t i = 0; i < w; i++) {
      char label[96];
      snprintf(label, sizeof label, "%s level %d node", what, level);
      check(label, (int)i, got[off + i].limb, want[off + i]);
    }
    off += w;
  }
}

// account_vectors (n = 2, 4): every level and the root vs zk_interface.json.
static void test_tree_vectors() {
  for (int v = 0; v < NUM_ACCOUNT_VECS; v++) {
    const AccountVec& av = ACCOUNT_VECS[v];
    std::string path = std::string(ZKLA_TEST_VECTOR_DIR) + "/" + av.source;
    Account* acc = nullptr;
    uint32_t n = 0;
    if (merkle_load_accounts(path.c_str(), &acc, &n, nullptr, 0) != MERKLE_OK || n != av.n) {
      g_checks++;
      g_fail++;
      fprintf(stderr, "FAIL tree: cannot load %s\n", path.c_str());
      free(acc);
      continue;
    }
    char what[64];
    snprintf(what, sizeof what, "build_merkle n=%u", n);
    check_tree(what, n, gpu_tree(acc, n), av.tree);
    free(acc);
  }
}

// example.json (n = 1024, 11 levels): GPU vs the CPU build of the same code.
static void test_tree_example_json() {
  Account* acc = nullptr;
  uint32_t n = 0;
  if (merkle_load_accounts(ZKLA_EXAMPLE_JSON, &acc, &n, nullptr, 0) != MERKLE_OK) {
    g_checks++;
    g_fail++;
    fprintf(stderr, "FAIL tree: cannot load example.json\n");
    return;
  }
  std::vector<Fr> want = cpu_tree(acc, n);
  check_tree("build_merkle vs cpu example.json", n, gpu_tree(acc, n), (const uint64_t(*)[4])want.data());
  uint64_t* r = want.back().limb;
  printf("example.json (n=%u) root: %016llx%016llx%016llx%016llx\n", n, (unsigned long long)r[3],
         (unsigned long long)r[2], (unsigned long long)r[1], (unsigned long long)r[0]);
  free(acc);
}

// build_merkle_host: root and full tree vs the spec vectors, and argument checks of both entry points.
static void test_api() {
  for (int v = 0; v < NUM_ACCOUNT_VECS; v++) {
    const AccountVec& av = ACCOUNT_VECS[v];
    std::string path = std::string(ZKLA_TEST_VECTOR_DIR) + "/" + av.source;
    Account* acc = nullptr;
    uint32_t n = 0;
    if (merkle_load_accounts(path.c_str(), &acc, &n, nullptr, 0) != MERKLE_OK) continue;  // reported above
    Fr root;
    std::vector<Fr> tree(2 * (size_t)n - 1);
    char what[64];
    snprintf(what, sizeof what, "build_merkle_host n=%u", n);
    check_u64(what, 0, build_merkle_host(acc, n, &root, tree.data()), MERKLE_OK);
    check("build_merkle_host root", (int)n, root.limb, av.tree[2 * n - 2]);
    check_tree(what, n, tree, av.tree);
    Fr root_only;  // h_tree is optional
    check_u64("build_merkle_host root only rc", 0, build_merkle_host(acc, n, &root_only, nullptr), MERKLE_OK);
    check("build_merkle_host root only", (int)n, root_only.limb, av.tree[2 * n - 2]);
    free(acc);
  }

  // Invalid arguments are rejected before any GPU work.
  Account acc[4] = {{0, 0, 0, 0, 0}, {0, 0, 0, 1, 0}, {0, 0, 0, 2, 0}, {0, 0, 0, 3, 0}};
  Fr root;
  Fr* d_tree = nullptr;
  Account* d_acc = nullptr;
  CUDA_CHECK(cudaMalloc(&d_tree, sizeof(Fr) * 7));
  CUDA_CHECK(cudaMalloc(&d_acc, sizeof(Account) * 4));
  check_u64("host n=3", 0, build_merkle_host(acc, 3, &root, nullptr), MERKLE_ERR_INVALID);
  check_u64("host n=0", 0, build_merkle_host(acc, 0, &root, nullptr), MERKLE_ERR_INVALID);
  check_u64("host n=2^17", 0, build_merkle_host(acc, 1u << 17, &root, nullptr), MERKLE_ERR_INVALID);
  check_u64("host NULL accounts", 0, build_merkle_host(nullptr, 4, &root, nullptr), MERKLE_ERR_INVALID);
  check_u64("host NULL root", 0, build_merkle_host(acc, 4, nullptr, nullptr), MERKLE_ERR_INVALID);
  acc[2].id = 7;
  check_u64("host id != index", 0, build_merkle_host(acc, 4, &root, nullptr), MERKLE_ERR_INVALID);
  acc[2].id = 2;
  acc[1].is_short = 2;
  check_u64("host is_short = 2", 0, build_merkle_host(acc, 4, &root, nullptr), MERKLE_ERR_INVALID);
  acc[1].is_short = 0;
  check_u64("host n=1 ok", 0, build_merkle_host(acc, 1, &root, nullptr), MERKLE_OK);
  check_u64("device n=6", 0, build_merkle(d_acc, 6, d_tree, 0), MERKLE_ERR_INVALID);
  check_u64("device NULL tree", 0, build_merkle(d_acc, 4, nullptr, 0), MERKLE_ERR_INVALID);
  check_u64("device NULL accounts", 0, build_merkle(nullptr, 4, d_tree, 0), MERKLE_ERR_INVALID);
  cudaFree(d_tree);
  cudaFree(d_acc);
}

// ---- phase 2: every builder variant ------------------------------------------------------------
static std::vector<Builder> all_variants() {
  std::vector<Builder> v;
  v.push_back({"naive", Builder::OPTIONS, {MERKLE_NAIVE, 256, true}});
  v.push_back({"naive+graph", Builder::GRAPH, {}});
  static char names[2][16][40];
  int k = 0;
  for (int compact = 1; compact >= 0; compact--, k++) {
    int j = 0;
    for (uint32_t tile = 2; tile <= kMaxTile; tile *= 2, j++) {
      snprintf(names[k][j], sizeof names[k][j], "fused tile=%u %s", tile, compact ? "compact" : "strided");
      v.push_back({names[k][j], Builder::OPTIONS, {MERKLE_FUSED, tile, (bool)compact}});
    }
  }
  return v;
}

// Deterministic test accounts with full 64-bit fields (exercise every limb of the pack), id = index.
// Test data only, not a synthetic account generator for experiments.
static std::vector<Account> test_accounts(uint32_t n) {
  std::vector<Account> a(n);
  uint64_t s = 0x9E3779B97F4A7C15ull;
  auto next = [&]() {  // splitmix64
    uint64_t z = (s += 0x9E3779B97F4A7C15ull);
    z = (z ^ (z >> 30)) * 0xBF58476D1CE4E5B9ull;
    z = (z ^ (z >> 27)) * 0x94D049BB133111EBull;
    return z ^ (z >> 31);
  };
  for (uint32_t i = 0; i < n; i++) a[i] = {next(), next(), next(), i, (uint32_t)(next() & 1)};
  return a;
}

// Compare two whole trees; report only the first mismatching node (large n would flood stderr).
static void check_same_tree(const char* what, uint32_t n, const std::vector<Fr>& got, const std::vector<Fr>& want) {
  g_checks++;
  size_t off = 0;
  int level = 0;
  for (uint32_t w = n; w >= 1; w /= 2, level++) {
    for (uint32_t i = 0; i < w; i++) {
      if (memcmp(got[off + i].limb, want[off + i].limb, sizeof(Fr)) != 0) {
        g_fail++;
        fprintf(stderr, "FAIL %s n=%u: first mismatch at level %d node %u\n", what, n, level, i);
        return;
      }
    }
    off += w;
  }
}

// (a) Every variant on account_vectors (n = 2, 4): every level vs zk_interface.json.
// (b) Every variant vs naive for n = 2^0 .. 2^16 (all levels): covers tiles larger than n, several
//     passes, and the MERKLE_MAX_N size the pipeline uses.
static void test_variants() {
  const std::vector<Builder> vars = all_variants();
  for (int v = 0; v < NUM_ACCOUNT_VECS; v++) {
    const AccountVec& av = ACCOUNT_VECS[v];
    std::vector<Account> acc(av.n);
    for (uint32_t i = 0; i < av.n; i++) {
      const AccountVecEntry& x = av.accounts[i];
      acc[i] = {x.collateral, x.size_abs, x.entry_price, x.id, x.is_short};
    }
    for (int soa = 0; soa <= 1; soa++) {
      for (const Builder& b : vars) {
        char what[80];
        snprintf(what, sizeof what, "%s%s n=%u", b.name, soa ? " (soa)" : "", av.n);
        check_tree(what, av.n, gpu_tree(acc.data(), av.n, b, soa), av.tree);
      }
      check_tree(soa ? "build_merkle_soa" : "build_merkle", av.n, gpu_tree(acc.data(), av.n, kApi, soa), av.tree);
    }
  }
  for (uint32_t n = 1; n <= MERKLE_MAX_N; n *= 2) {
    std::vector<Account> acc = test_accounts(n);
    std::vector<Fr> want = gpu_tree(acc.data(), n, vars[0]);
    if (n <= 1024) check_same_tree("naive vs cpu", n, want, cpu_tree(acc.data(), n));
    for (size_t k = 1; k < vars.size(); k++) check_same_tree(vars[k].name, n, gpu_tree(acc.data(), n, vars[k]), want);
    for (size_t k = 0; k < vars.size(); k++) {
      char what[80];
      snprintf(what, sizeof what, "%s (soa)", vars[k].name);
      check_same_tree(what, n, gpu_tree(acc.data(), n, vars[k], true), want);
    }
    check_same_tree("build_merkle (default)", n, gpu_tree(acc.data(), n), want);
    check_same_tree("build_merkle_soa (default)", n, gpu_tree(acc.data(), n, kApi, true), want);
  }

  // Invalid tile sizes are rejected.
  Fr* d_tree = nullptr;
  Account* d_acc = nullptr;
  CUDA_CHECK(cudaMalloc(&d_tree, sizeof(Fr) * 7));
  CUDA_CHECK(cudaMalloc(&d_acc, sizeof(Account) * 4));
  check_u64("tile=0", 0, build_merkle_with(d_acc, 4, d_tree, 0, {MERKLE_FUSED, 0, true}), MERKLE_ERR_INVALID);
  check_u64("tile=1", 0, build_merkle_with(d_acc, 4, d_tree, 0, {MERKLE_FUSED, 1, true}), MERKLE_ERR_INVALID);
  check_u64("tile=3", 0, build_merkle_with(d_acc, 4, d_tree, 0, {MERKLE_FUSED, 3, true}), MERKLE_ERR_INVALID);
  check_u64("tile=1024", 0, build_merkle_with(d_acc, 4, d_tree, 0, {MERKLE_FUSED, 1024, true}), MERKLE_ERR_INVALID);
  check_u64("variant=7", 0, build_merkle_with(d_acc, 4, d_tree, 0, {(MerkleVariant)7, 256, true}), MERKLE_ERR_INVALID);

  // build_merkle_soa argument checks: NULL struct, any NULL array, bad n, NULL tree.
  uint64_t* d_u64 = nullptr;
  uint8_t* d_u8 = nullptr;
  CUDA_CHECK(cudaMalloc(&d_u64, sizeof(uint64_t) * 4));
  CUDA_CHECK(cudaMalloc(&d_u8, 4));
  const MerkleAccountsSoA ok = {d_u64, d_u64, d_u64, d_u64, d_u8};
  check_u64("soa NULL struct", 0, build_merkle_soa(nullptr, 4, d_tree, 0), MERKLE_ERR_INVALID);
  for (int f = 0; f < 5; f++) {
    MerkleAccountsSoA bad = ok;
    if (f == 0) bad.id = nullptr;
    if (f == 1) bad.collateral = nullptr;
    if (f == 2) bad.size_abs = nullptr;
    if (f == 3) bad.entry_price = nullptr;
    if (f == 4) bad.is_short = nullptr;
    check_u64("soa NULL array", f, build_merkle_soa(&bad, 4, d_tree, 0), MERKLE_ERR_INVALID);
  }
  check_u64("soa n=6", 0, build_merkle_soa(&ok, 6, d_tree, 0), MERKLE_ERR_INVALID);
  check_u64("soa NULL tree", 0, build_merkle_soa(&ok, 4, nullptr, 0), MERKLE_ERR_INVALID);
  cudaFree(d_u64);
  cudaFree(d_u8);
  cudaFree(d_tree);
  cudaFree(d_acc);
}

int main() {
  test_round_keys();
  test_permutation();
  test_compress();
  test_accounts_and_pack();
  test_padding_example_json();
  test_io_validation();
  test_tree_vectors();
  test_tree_example_json();
  test_api();
  test_variants();
  if (g_fail) {
    fprintf(stderr, "test_merkle: %d of %d checks failed\n", g_fail, g_checks);
    return 1;
  }
  printf("test_merkle: all %d checks passed (round keys, %d permutation, %d compress, %d account vectors "
         "incl. pack, example.json padding, io validation, tree all levels, API, all variants AoS+SoA n=1..2^16; CPU+GPU)\n",
         g_checks, NUM_PERM_VECS, NUM_COMPRESS_VECS, NUM_ACCOUNT_VECS);
  return 0;
}
