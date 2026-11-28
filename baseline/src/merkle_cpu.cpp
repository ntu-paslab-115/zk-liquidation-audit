// CPU Poseidon2 Merkle tree (member 6). Spec: interfaces/zk_interface.json. Output layout: as merkle.h.
//
// Work: n leaf hashes (leaf = Compress(pack, 0)) and n - 1 node hashes (node = Compress(left, right)),
// 2n - 1 Poseidon2 permutations in total. Hashes inside one level are independent; a level needs the
// whole level below it, so levels run in order.
//
// Variants:
//   scalar  one thread, levels and nodes in order.
//   omp     one parallel region; each level is an `omp for` (static schedule), whose implicit barrier
//           is the level-to-level synchronization. The top levels have fewer nodes than threads, so
//           threads idle there; with n = 2^16 the last 6 levels hold 63 of the 131,071 hashes.
//   omp_avx512  the omp structure over blocks of 8 nodes, 8 hashes per AVX-512 IFMA instruction stream
//           (src/merkle_avx512.cpp; only that file is compiled with AVX-512 flags).
//
// The tree is built in Montgomery form in the caller's buffer and converted to standard form at the
// end (2n - 1 multiplications, about 0.5% of the work), so the build allocates nothing.
#include <omp.h>

#include <cstddef>

#include "cpu_baseline.h"
#include "fr64.h"
#include "merkle_avx512.h"
#include "poseidon2_cpu.h"
#include "poseidon2_bn254_w2.h"  // merkle_tree/params: round keys, standard form

namespace zkla::cpu {

using std::size_t;

const Poseidon2Keys& poseidon2_keys() {
  static const Poseidon2Keys keys = [] {
    Poseidon2Keys k;
    for (int r = 0; r < 6; r++)
      for (int e = 0; e < 2; e++) {
        Fr x;
        for (int l = 0; l < 4; l++) x.limb[l] = POSEIDON2_RC_FULL[r][e][l];
        k.full[r][e] = fr::to_mont(x);
      }
    for (int r = 0; r < 50; r++) {
      Fr x;
      for (int l = 0; l < 4; l++) x.limb[l] = POSEIDON2_RC_PARTIAL[r][l];
      k.partial[r] = fr::to_mont(x);
    }
    return k;
  }();
  return keys;
}

const char* merkle_variant_name(MerkleVariant v) {
  switch (v) {
    case MerkleVariant::Scalar: return "scalar";
    case MerkleVariant::Omp: return "omp";
    case MerkleVariant::OmpAvx512: return "omp_avx512";
  }
  return "?";
}

bool cpu_has_avx512_ifma() {
  static const bool ok = __builtin_cpu_supports("avx512f") && __builtin_cpu_supports("avx512ifma");
  return ok;
}

namespace {

// pack in standard form (< 2^209 < p, so it is already a field element).
inline Fr pack(const AccountsView& a, size_t i) {
  return Fr{{a.collateral[i], a.size_abs[i], a.entry_price[i], a.id[i] | ((uint64_t)a.is_short[i] << 16)}};
}

inline Fr leaf_mont(const Poseidon2Keys& k, const AccountsView& a, size_t i) {
  return p2::compress(k, fr::to_mont(pack(a, i)), fr::ZERO);
}

void build_scalar(const Poseidon2Keys& k, const AccountsView& a, size_t n, Fr* t) {
  for (size_t i = 0; i < n; i++) t[i] = leaf_mont(k, a, i);
  size_t in = 0, out = n;
  for (size_t m = n / 2; m > 0; m /= 2) {
    for (size_t j = 0; j < m; j++) t[out + j] = p2::compress(k, t[in + 2 * j], t[in + 2 * j + 1]);
    in = out;
    out += m;
  }
  for (size_t i = 0; i < 2 * n - 1; i++) t[i] = fr::from_mont(t[i]);
}

void build_omp(const Poseidon2Keys& k, const AccountsView& a, size_t n, Fr* t) {
  const int64_t nn = (int64_t)n;
#pragma omp parallel
  {
#pragma omp for schedule(static)
    for (int64_t i = 0; i < nn; i++) t[i] = leaf_mont(k, a, (size_t)i);
    int64_t in = 0, out = nn;
    for (int64_t m = nn / 2; m > 0; m /= 2) {
#pragma omp for schedule(static)
      for (int64_t j = 0; j < m; j++) t[out + j] = p2::compress(k, t[in + 2 * j], t[in + 2 * j + 1]);
      in = out;  // every thread keeps its own copy of the level offsets
      out += m;
    }
#pragma omp for schedule(static)
    for (int64_t i = 0; i < 2 * nn - 1; i++) t[i] = fr::from_mont(t[i]);
  }
}

}  // namespace

int build_merkle_cpu(const AccountsView& a, uint32_t n, Fr* tree, MerkleVariant v) {
  if (n == 0 || n > (1u << 16) || (n & (n - 1)) != 0) return CPU_ERR_INVALID;
  if (!tree || !a.id || !a.collateral || !a.size_abs || !a.entry_price || !a.is_short) return CPU_ERR_INVALID;
  const Poseidon2Keys& k = poseidon2_keys();
  switch (v) {
    case MerkleVariant::Scalar: build_scalar(k, a, n, tree); return CPU_OK;
    case MerkleVariant::Omp: build_omp(k, a, n, tree); return CPU_OK;
    case MerkleVariant::OmpAvx512:
      if (!cpu_has_avx512_ifma()) return CPU_ERR_UNSUPPORTED;
      detail::build_omp_avx512(a, n, tree);
      return CPU_OK;
  }
  return CPU_ERR_INVALID;
}

int fr_mul_avx512(const Fr* a, const Fr* b, Fr* out, size_t count) {
  if (!cpu_has_avx512_ifma()) return CPU_ERR_UNSUPPORTED;
  detail::fr_mul_avx512_batch(a, b, out, count);
  return CPU_OK;
}

int fr_add_avx512(const Fr* a, const Fr* b, Fr* out, size_t count) {
  if (!cpu_has_avx512_ifma()) return CPU_ERR_UNSUPPORTED;
  detail::fr_add_avx512_batch(a, b, out, count);
  return CPU_OK;
}

int poseidon2_compress_avx512(const Fr* left, const Fr* right, Fr* out, size_t count) {
  if (!cpu_has_avx512_ifma()) return CPU_ERR_UNSUPPORTED;
  detail::poseidon2_compress_avx512_batch(left, right, out, count);
  return CPU_OK;
}

void poseidon2_permutation_cpu(const Fr in[2], Fr out[2]) {
  Fr a = fr::to_mont(in[0]), b = fr::to_mont(in[1]);
  p2::permute(poseidon2_keys(), a, b);
  out[0] = fr::from_mont(a);
  out[1] = fr::from_mont(b);
}

Fr poseidon2_compress_cpu(const Fr& left, const Fr& right) {
  return fr::from_mont(p2::compress(poseidon2_keys(), fr::to_mont(left), fr::to_mont(right)));
}

Fr leaf_pack_cpu(uint64_t id, uint64_t collateral, uint64_t size_abs, uint64_t entry_price, uint8_t is_short) {
  return Fr{{collateral, size_abs, entry_price, id | ((uint64_t)is_short << 16)}};
}

}  // namespace zkla::cpu
