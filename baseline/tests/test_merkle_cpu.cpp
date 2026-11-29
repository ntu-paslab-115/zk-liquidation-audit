// Tests of the CPU baseline Merkle tree (member 6).
//
//   1. Fr arithmetic vs Python big integers      (fr_vectors.h, from merkle_tree/tests/gen_fr_vectors.py)
//   2. Poseidon2 permutation and compress          (test_vectors.h, from zk_interface.json)
//   3. pack and every tree level of account_vectors (n = 2, 4), every variant
//   4. example.json (n = 1024) root, loaded with member 1's merkle_load_accounts
//   5. whole tree vs member 1's GPU build_merkle_host for n = 1 .. 2^16 (random accounts), every variant,
//      omp and omp_avx512 with several thread counts. Skipped if no CUDA device is visible.
//   AVX-512 (if the CPU has IFMA; otherwise omp_avx512 must return CPU_ERR_UNSUPPORTED):
//   1b. 8-lane Fr mul / add vs Python big integers and vs the scalar fr64.h on 200,000 random pairs
//   2b. 8-lane compress vs the spec's compress vectors and vs the scalar compress on 20,000 random pairs
//
// usage: test_merkle_cpu      exit code 0 = all passed
#include <cuda_runtime_api.h>
#include <omp.h>

#include <algorithm>
#include <cstdio>
#include <random>
#include <cstdlib>
#include <cstring>
#include <string>
#include <vector>

#include "../src/fr64.h"
#include "cpu_baseline.h"
#include "fr_vectors.h"
#include "merkle.h"
#include "test_vectors.h"

using zkla::cpu::MerkleVariant;
namespace fr = zkla::cpu::fr;
using CFr = zkla::cpu::Fr;

namespace {

int g_fail = 0;

void check(bool ok, const std::string& what) {
  if (!ok) {
    g_fail++;
    if (g_fail <= 20) fprintf(stderr, "FAIL: %s\n", what.c_str());
  }
}

CFr from4(const uint64_t v[4]) { return CFr{{v[0], v[1], v[2], v[3]}}; }
bool eq4(const CFr& a, const uint64_t v[4]) { return fr::eq(a, from4(v)); }

std::string hex(const CFr& x) {
  char b[65];
  snprintf(b, sizeof b, "%016llx%016llx%016llx%016llx", (unsigned long long)x.limb[3], (unsigned long long)x.limb[2],
           (unsigned long long)x.limb[1], (unsigned long long)x.limb[0]);
  return b;
}

// SoA copy of a set of accounts (what AccountsView points into).
struct Soa {
  std::vector<uint64_t> id, collateral, size_abs, entry_price;
  std::vector<uint8_t> is_short;
  explicit Soa(size_t n) : id(n), collateral(n), size_abs(n), entry_price(n), is_short(n) {}
  zkla::cpu::AccountsView view() const {
    return {id.data(), collateral.data(), size_abs.data(), entry_price.data(), is_short.data()};
  }
  void set(size_t i, const Account& a) {
    id[i] = a.id;
    collateral[i] = a.collateral;
    size_abs[i] = a.size_abs;
    entry_price[i] = a.entry_price;
    is_short[i] = (uint8_t)a.is_short;
  }
};

const bool kAvx = zkla::cpu::cpu_has_avx512_ifma();
const std::vector<MerkleVariant> kVariants = kAvx ? std::vector<MerkleVariant>{MerkleVariant::Scalar, MerkleVariant::Omp,
                                                                                MerkleVariant::OmpAvx512}
                                                  : std::vector<MerkleVariant>{MerkleVariant::Scalar, MerkleVariant::Omp};

bool lt_p(const CFr& x) {
  const uint64_t p[4] = {fr::P0, fr::P1, fr::P2, fr::P3};
  for (int l = 3; l >= 0; l--)
    if (x.limb[l] != p[l]) return x.limb[l] < p[l];
  return false;
}

// Random elements < p: mostly uniform, some with small or all-ones limbs, plus 0, 1, p - 1, p - 2.
std::vector<CFr> random_elements(size_t count, uint64_t seed) {
  std::mt19937_64 rng(seed);
  std::vector<CFr> v = {CFr{{0, 0, 0, 0}}, CFr{{1, 0, 0, 0}}, CFr{{fr::P0 - 1, fr::P1, fr::P2, fr::P3}},
                        CFr{{fr::P0 - 2, fr::P1, fr::P2, fr::P3}}};
  while (v.size() < count) {
    CFr x;
    for (int l = 0; l < 4; l++) {
      const uint64_t kind = rng() % 8;
      x.limb[l] = kind == 0 ? 0 : kind == 1 ? ~0ull : kind == 2 ? rng() % 1000 : rng();
    }
    x.limb[3] &= 0x3fffffffffffffffull;
    if (lt_p(x)) v.push_back(x);
  }
  return v;
}

void test_fr() {
  check(fr::P0 == PY_P[0] && fr::P1 == PY_P[1] && fr::P2 == PY_P[2] && fr::P3 == PY_P[3], "p");
  check(eq4(fr::R2, PY_R2), "R^2 mod p");
  check(eq4(fr::ONE_MONT, PY_ONE_MONT), "R mod p");
  int bad = 0;
  for (int i = 0; i < FR_NUM_CASES; i++) {
    const FrCase& c = FR_CASES[i];
    const CFr a = from4(c.a), b = from4(c.b);
    const CFr am = fr::to_mont(a), bm = fr::to_mont(b);
    bool ok = eq4(fr::add(a, b), c.add) && eq4(fr::sub(a, b), c.sub) && eq4(am, c.a_mont) &&
              eq4(fr::from_mont(fr::mul(am, bm)), c.mul) && fr::eq(fr::from_mont(am), a);
    if (!ok && bad++ < 5) check(false, "fr case " + std::to_string(i));
  }
  if (bad > 5) check(false, "fr: " + std::to_string(bad) + " cases wrong in total");
  printf("fr: %d cases\n", FR_NUM_CASES);
}

void test_fr_avx512() {
  // Python vectors (5,185 cases: not a multiple of 8, so the last block is partly masked)
  std::vector<CFr> a(FR_NUM_CASES), b(FR_NUM_CASES), mul(FR_NUM_CASES), add(FR_NUM_CASES);
  for (int i = 0; i < FR_NUM_CASES; i++) {
    a[i] = from4(FR_CASES[i].a);
    b[i] = from4(FR_CASES[i].b);
  }
  check(zkla::cpu::fr_mul_avx512(a.data(), b.data(), mul.data(), a.size()) == zkla::cpu::CPU_OK, "fr_mul_avx512 ok");
  zkla::cpu::fr_add_avx512(a.data(), b.data(), add.data(), a.size());
  int bad = 0;
  for (int i = 0; i < FR_NUM_CASES; i++)
    if (!(eq4(mul[i], FR_CASES[i].mul) && eq4(add[i], FR_CASES[i].add)) && bad++ < 5)
      check(false, "avx512 fr case " + std::to_string(i));
  // vs the scalar code
  const size_t count = 200003;
  a = random_elements(count, 11);
  b = random_elements(count, 12);
  mul.resize(count);
  add.resize(count);
  zkla::cpu::fr_mul_avx512(a.data(), b.data(), mul.data(), count);
  zkla::cpu::fr_add_avx512(a.data(), b.data(), add.data(), count);
  for (size_t i = 0; i < count; i++) {
    const CFr m = fr::from_mont(fr::mul(fr::to_mont(a[i]), fr::to_mont(b[i])));
    if (!(fr::eq(mul[i], m) && fr::eq(add[i], fr::add(a[i], b[i]))) && bad++ < 5)
      check(false, "avx512 fr random " + std::to_string(i) + ": a " + hex(a[i]) + " b " + hex(b[i]));
  }
  if (bad > 5) check(false, "avx512 fr: " + std::to_string(bad) + " wrong in total");
  printf("fr avx512: %d Python cases, %zu random pairs vs scalar\n", FR_NUM_CASES, count);
}

void test_hash_avx512() {
  std::vector<CFr> l(NUM_COMPRESS_VECS), r(NUM_COMPRESS_VECS), out(NUM_COMPRESS_VECS);
  for (int i = 0; i < NUM_COMPRESS_VECS; i++) {
    l[i] = from4(COMPRESS_VECS[i].left);
    r[i] = from4(COMPRESS_VECS[i].right);
  }
  zkla::cpu::poseidon2_compress_avx512(l.data(), r.data(), out.data(), l.size());
  for (int i = 0; i < NUM_COMPRESS_VECS; i++)
    check(eq4(out[i], COMPRESS_VECS[i].out), "avx512 compress vector " + std::to_string(i));
  const size_t count = 20005;
  l = random_elements(count, 21);
  r = random_elements(count, 22);
  out.resize(count);
  zkla::cpu::poseidon2_compress_avx512(l.data(), r.data(), out.data(), count);
  int bad = 0;
  for (size_t i = 0; i < count; i++)
    if (!fr::eq(out[i], zkla::cpu::poseidon2_compress_cpu(l[i], r[i])) && bad++ < 5)
      check(false, "avx512 compress random " + std::to_string(i));
  if (bad > 5) check(false, "avx512 compress: " + std::to_string(bad) + " wrong in total");
  printf("poseidon2 avx512: %d compress vectors, %zu random pairs vs scalar\n", NUM_COMPRESS_VECS, count);
}

void test_hash() {
  for (int i = 0; i < NUM_PERM_VECS; i++) {
    const PermVec& v = PERM_VECS[i];
    CFr in[2] = {from4(v.in0), from4(v.in1)}, out[2];
    zkla::cpu::poseidon2_permutation_cpu(in, out);
    check(eq4(out[0], v.out0) && eq4(out[1], v.out1), "permutation vector " + std::to_string(i));
  }
  for (int i = 0; i < NUM_COMPRESS_VECS; i++) {
    const CompressVec& v = COMPRESS_VECS[i];
    check(eq4(zkla::cpu::poseidon2_compress_cpu(from4(v.left), from4(v.right)), v.out),
          "compress vector " + std::to_string(i));
  }
  printf("poseidon2: %d permutation + %d compress vectors\n", NUM_PERM_VECS, NUM_COMPRESS_VECS);
}

void test_account_vectors() {
  for (int vi = 0; vi < NUM_ACCOUNT_VECS; vi++) {
    const AccountVec& v = ACCOUNT_VECS[vi];
    Soa s(v.n);
    for (uint32_t i = 0; i < v.n; i++) {
      const AccountVecEntry& e = v.accounts[i];
      s.set(i, Account{e.collateral, e.size_abs, e.entry_price, e.id, e.is_short});
      check(eq4(zkla::cpu::leaf_pack_cpu(e.id, e.collateral, e.size_abs, e.entry_price, (uint8_t)e.is_short), e.pack),
            std::string("pack ") + v.source + " account " + std::to_string(i));
    }
    for (MerkleVariant var : kVariants) {
      std::vector<CFr> tree(2 * v.n - 1);
      check(zkla::cpu::build_merkle_cpu(s.view(), v.n, tree.data(), var) == zkla::cpu::CPU_OK, "build ok");
      for (uint32_t i = 0; i < 2 * v.n - 1; i++)
        check(eq4(tree[i], v.tree[i]), std::string(v.source) + " " + zkla::cpu::merkle_variant_name(var) +
                                           " node " + std::to_string(i));
    }
  }
  printf("account_vectors: %d trees, every level, %zu variants\n", NUM_ACCOUNT_VECS, kVariants.size());
}

void test_example_json() {
  // Root printed by member 1's README and used in member 2's README for example.json.
  const char* want = "2f535ee3beb80bfff451488737d36a424af3b9ceb2255fa6b802b2fe3c7f6688";
  Account* acc = nullptr;
  uint32_t n = 0;
  char err[256];
  if (merkle_load_accounts(ZKLA_EXAMPLE_JSON, &acc, &n, err, sizeof err) != MERKLE_OK) {
    check(false, std::string("load example.json: ") + err);
    return;
  }
  Soa s(n);
  for (uint32_t i = 0; i < n; i++) s.set(i, acc[i]);
  free(acc);
  for (MerkleVariant var : kVariants) {
    std::vector<CFr> tree(2 * n - 1);
    zkla::cpu::build_merkle_cpu(s.view(), n, tree.data(), var);
    check(hex(tree[2 * n - 2]) == want, std::string("example.json root (") + zkla::cpu::merkle_variant_name(var) +
                                            "): " + hex(tree[2 * n - 2]));
  }
  printf("example.json: n = %u, root %s\n", n, want);
}

// Same generator as merkle_tree/bench/bench_merkle.cu (fill_accounts), so the inputs match the GPU bench.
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

void test_vs_gpu() {
  int devices = 0;
  if (cudaGetDeviceCount(&devices) != cudaSuccess || devices == 0) {
    cudaGetLastError();
    printf("vs GPU: SKIPPED (no CUDA device)\n");
    return;
  }
  const int max_threads = omp_get_max_threads();
  const int thread_counts[] = {1, 3, max_threads};
  for (int lg = 0; lg <= 16; lg++) {
    const uint32_t n = 1u << lg;
    std::vector<Account> acc(n);
    fill_accounts(acc.data(), n);
    std::vector<Fr> gpu(2 * n - 1);
    Fr root;
    if (build_merkle_host(acc.data(), n, &root, gpu.data()) != MERKLE_OK) {
      check(false, "GPU build_merkle_host n = " + std::to_string(n));
      continue;
    }
    Soa s(n);
    for (uint32_t i = 0; i < n; i++) s.set(i, acc[i]);
    std::vector<CFr> cpu(2 * n - 1);
    zkla::cpu::build_merkle_cpu(s.view(), n, cpu.data(), MerkleVariant::Scalar);
    check(std::memcmp(cpu.data(), gpu.data(), sizeof(Fr) * (2 * n - 1)) == 0,
          "scalar vs GPU tree, n = " + std::to_string(n));
    for (MerkleVariant var : kVariants) {
      if (var == MerkleVariant::Scalar) continue;
      for (int t : thread_counts) {
        omp_set_num_threads(t);
        std::fill(cpu.begin(), cpu.end(), CFr{});
        zkla::cpu::build_merkle_cpu(s.view(), n, cpu.data(), var);
        check(std::memcmp(cpu.data(), gpu.data(), sizeof(Fr) * (2 * n - 1)) == 0,
              std::string(zkla::cpu::merkle_variant_name(var)) + "(" + std::to_string(t) + ") vs GPU tree, n = " +
                  std::to_string(n));
      }
    }
  }
  omp_set_num_threads(max_threads);
  printf("vs GPU: whole tree, n = 1 .. 2^16, scalar, omp%s with 1, 3, %d threads\n", kAvx ? " and omp_avx512" : "",
         max_threads);
}

}  // namespace

int main() {
  static_assert(sizeof(CFr) == sizeof(Fr), "CPU and GPU Fr must have the same layout");
  test_fr();
  test_hash();
  if (kAvx) {
    test_fr_avx512();
    test_hash_avx512();
  } else {
    printf("avx512: SKIPPED (this CPU has no AVX-512 IFMA)\n");
  }
  test_account_vectors();
  test_example_json();
  test_vs_gpu();
  {  // argument checks
    CFr t;
    Soa s(1);
    check(zkla::cpu::build_merkle_cpu(s.view(), 3, &t, MerkleVariant::Scalar) == zkla::cpu::CPU_ERR_INVALID, "n = 3");
    check(zkla::cpu::build_merkle_cpu(s.view(), 0, &t, MerkleVariant::Scalar) == zkla::cpu::CPU_ERR_INVALID, "n = 0");
    check(zkla::cpu::build_merkle_cpu(s.view(), 1u << 17, &t, MerkleVariant::Scalar) == zkla::cpu::CPU_ERR_INVALID,
          "n = 2^17");
    if (!kAvx)
      check(zkla::cpu::build_merkle_cpu(s.view(), 1, &t, MerkleVariant::OmpAvx512) == zkla::cpu::CPU_ERR_UNSUPPORTED,
            "omp_avx512 without IFMA");
  }
  if (g_fail) {
    printf("FAILED: %d checks\n", g_fail);
    return 1;
  }
  printf("ALL PASS\n");
  return 0;
}
