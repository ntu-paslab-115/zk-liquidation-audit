// CPU Poseidon2 Merkle tree with AVX-512 IFMA and OpenMP (member 6): variant omp_avx512.
//
// Same work and output as merkle_cpu.cpp (2n - 1 Poseidon2 compressions, tree in standard form), but every
// compression step runs on 8 hashes at once: lane k of every vector belongs to hash k (src/fr_avx512.h).
// The 8 hashes of a block are 8 neighbouring nodes of the same level, which are independent.
//
// Per level: the parents are split into calls of 16 (two groups of 8, interleaved: see permute), the calls
// into threads (`omp for`, static schedule), with the same level-by-level barrier as the omp variant. Levels
// with fewer than 16 parents per thread use calls of one group of 8, so more threads get work. A group of
// parents j .. j+7 reads its 16 children (16 consecutive tree nodes): the left children are the even nodes,
// the right children the odd nodes (one masked gather per limb). Fewer than 8 parents: some lanes unused.
//
// Measured on A1 (Xeon w9-3475X, one thread, n = 2^16; README): one group per call 117 ms, two 86 ms,
// four 92 ms (four groups no longer fit in the 32 vector registers); lazy reduction then 74 ms.
//
// Every level is written in standard form: the children are converted into Montgomery form when read
// (2 multiplications) and the parent back when written (1), 3 of the about 190 multiplications of a
// compression. So the caller's buffer is the only memory used, as in the other variants.
//
// This file is compiled with -mavx512f -mavx512ifma (CMakeLists.txt); it includes no inline code shared
// with the scalar files, so no AVX-512 instruction can end up in a function the other files call.
#include "merkle_avx512.h"

#include <immintrin.h>
#include <omp.h>

#include <cstdint>

#include "fr_avx512.h"
#include "poseidon2_bn254_w2.h"  // merkle_tree/params: round keys, standard form

namespace zkla::cpu::detail {

namespace {

using avx::F8;

#define ZKLA_AI [[gnu::always_inline]] inline
// Loop over the G groups, always fully unrolled (otherwise the group state can end up in memory).
#define ZKLA_FOR_G _Pragma("GCC unroll 8") for (int g = 0; g < G; g++)

// Round keys in 52-bit Montgomery form (broadcast to all lanes when used).
struct Keys8 {
  uint64_t full[6][2][5];
  uint64_t partial[50][5];
};

void key_to_mont52(const uint64_t s[4], uint64_t out[5]) {
  const __m512i x[4] = {avx::bc(s[0]), avx::bc(s[1]), avx::bc(s[2]), avx::bc(s[3])};
  const F8 m = avx::to_mont(avx::from_u64x4(x));
  for (int j = 0; j < 5; j++) out[j] = (uint64_t)_mm_cvtsi128_si64(_mm512_castsi512_si128(m.l[j]));
}

const Keys8& keys8() {
  static const Keys8 keys = [] {
    Keys8 k;
    for (int r = 0; r < 6; r++)
      for (int e = 0; e < 2; e++) key_to_mont52(POSEIDON2_RC_FULL[r][e], k.full[r][e]);
    for (int r = 0; r < 50; r++) key_to_mont52(POSEIDON2_RC_PARTIAL[r], k.partial[r]);
    return k;
  }();
  return keys;
}

// Same steps as poseidon2_cpu.h, on G independent groups of 8 hashes (a[g], b[g] = state of group g).
// Every step is written as a loop over the groups, so the core gets G independent multiplications in a
// row: while one group's multiplication waits for its previous step, it can execute another group's.
//
// Lazy reduction (the scalar code reduces after every addition; here only where a bound requires it):
//   * x^5 accepts any normalized input < 8p and returns a value < p: x < 5p gives x^2 < 1.39p,
//     x^4 < 1.03p (mul_lazy, no subtraction) and x^4 * x < 1.08p before the one final subtraction.
//   * full rounds: M_E outputs are kept as plain sums (< 3p, limbs not even carried); adding the next
//     round key and one carry propagation give the x^5 input (< 4p). No reduction at all.
//   * partial rounds: element 0 the same (2y + b + key < 4p). Element 1, b' = y + 3b, goes through no
//     multiplication for 50 rounds, so it is reduced every round: < 4p -> < p (two subtractions).
//   * the end: Compress = b + right (< 4p) stays unreduced; from_mont (the caller converts every result
//     back to standard form) maps any normalized value < 2^260 to [0, p].
// Bounds are on the value; every comparison and multiplication input is carry-propagated first.
template <int G>
ZKLA_AI void sbox(F8 (&x)[G]) {  // x normalized, < 8p -> x^5 < p
  F8 x2[G], x4[G];
  ZKLA_FOR_G x2[g] = avx::mul_lazy(x[g], x[g]);
  ZKLA_FOR_G x4[g] = avx::mul_lazy(x2[g], x2[g]);
  ZKLA_FOR_G x[g] = avx::mul(x4[g], x[g]);
}

// x = normalize(s + key) for both elements, x^5. s: plain sums < 3p.
template <int G>
ZKLA_AI void full_round(const uint64_t rk[2][5], F8 (&a)[G], F8 (&b)[G]) {
  const F8 k0 = avx::broadcast(rk[0]), k1 = avx::broadcast(rk[1]);
  ZKLA_FOR_G {
    a[g] = avx::add_lazy(a[g], k0);
    avx::normalize(a[g]);
    b[g] = avx::add_lazy(b[g], k1);
    avx::normalize(b[g]);
  }
  sbox<G>(a);
  sbox<G>(b);
  ZKLA_FOR_G {  // M_E: (2a + b, a + 2b), each < 3p
    const F8 s = avx::add_lazy(a[g], b[g]);
    a[g] = avx::add_lazy(s, a[g]);
    b[g] = avx::add_lazy(s, b[g]);
  }
}

template <int G>
[[gnu::noinline]] void permute(const Keys8& k, F8 (&a)[G], F8 (&b)[G]) {
  ZKLA_FOR_G {  // M_E on the input (< p each) -> plain sums < 3p
    const F8 s = avx::add_lazy(a[g], b[g]);
    a[g] = avx::add_lazy(s, a[g]);
    b[g] = avx::add_lazy(s, b[g]);
  }
  for (int r = 0; r < 3; r++) full_round<G>(k.full[r], a, b);
  ZKLA_FOR_G {  // b: < 3p -> < p for the partial rounds
    avx::normalize(b[g]);
    b[g] = avx::reduce_4p(b[g]);
  }
  for (int r = 0; r < 50; r++) {
    const F8 rk = avx::broadcast(k.partial[r]);
    ZKLA_FOR_G {  // a: sum < 3p, + key < 4p
      a[g] = avx::add_lazy(a[g], rk);
      avx::normalize(a[g]);
    }
    sbox<G>(a);   // y = a^5 < p
    ZKLA_FOR_G {  // M_I: (2y + b, y + 3b)
      const F8 s = avx::add_lazy(a[g], b[g]);  // y + b
      F8 b3 = avx::add_lazy(avx::add_lazy(s, b[g]), b[g]);
      avx::normalize(b3);
      a[g] = avx::add_lazy(s, a[g]);  // < 3p, plain sum
      b[g] = avx::reduce_4p(b3);      // < p
    }
  }
  for (int r = 3; r < 6; r++) full_round<G>(k.full[r], a, b);
}

// Montgomery form in and out: h[g] = Compress(left[g], right[g]), normalized but only < 4p (see above);
// every caller passes it to from_mont.
template <int G>
ZKLA_AI void compress(const Keys8& k, const F8 (&left)[G], const F8 (&right)[G], F8 (&h)[G]) {
  F8 a[G], b[G];
  ZKLA_FOR_G {
    a[g] = left[g];
    b[g] = right[g];
  }
  permute<G>(k, a, b);
  ZKLA_FOR_G {
    h[g] = avx::add_lazy(b[g], right[g]);
    avx::normalize(h[g]);
  }
}

// Fr arrays (standard form, 4 x uint64_t per element) <-> 8 lanes. Lane k <-> src[k * stride]; lanes
// outside `mask` are not read (zero) or not written.
ZKLA_AI F8 load_fr(const Fr* src, int stride, __mmask8 mask) {
  const long long s = 4LL * stride;
  const __m512i idx = _mm512_setr_epi64(0, s, 2 * s, 3 * s, 4 * s, 5 * s, 6 * s, 7 * s);
  const long long* base = reinterpret_cast<const long long*>(src);
  __m512i x[4];
  for (int j = 0; j < 4; j++) x[j] = _mm512_mask_i64gather_epi64(_mm512_setzero_si512(), mask, idx, base + j, 8);
  return avx::from_u64x4(x);
}

ZKLA_AI void store_fr(Fr* dst, __mmask8 mask, const F8& v) {
  const __m512i idx = _mm512_setr_epi64(0, 4, 8, 12, 16, 20, 24, 28);
  long long* base = reinterpret_cast<long long*>(dst);
  __m512i x[4];
  avx::to_u64x4(v, x);
  for (int j = 0; j < 4; j++) _mm512_mask_i64scatter_epi64(base + j, mask, idx, x[j], 8);
}

inline __mmask8 lanes(std::size_t cnt) { return cnt >= 8 ? (__mmask8)0xff : (__mmask8)((1u << cnt) - 1); }

// pack = collateral | size_abs << 64 | entry_price << 128 | (id | is_short << 16) << 192, in Montgomery form,
// for accounts i0 .. i0+7. The arrays are SoA, so each field of 8 accounts is one 64-byte load.
ZKLA_AI F8 load_pack8(const AccountsView& a, std::size_t i0) {
  __m512i x[4];
  x[0] = _mm512_loadu_si512(a.collateral + i0);
  x[1] = _mm512_loadu_si512(a.size_abs + i0);
  x[2] = _mm512_loadu_si512(a.entry_price + i0);
  const __m512i sh = _mm512_cvtepu8_epi64(_mm_loadl_epi64(reinterpret_cast<const __m128i*>(a.is_short + i0)));
  x[3] = _mm512_or_si512(_mm512_loadu_si512(a.id + i0), _mm512_slli_epi64(sh, 16));
  return avx::to_mont(avx::from_u64x4(x));
}

// Leaves i0 .. i0+8G-1.
template <int G>
void leaf_group(const Keys8& k, const AccountsView& a, std::size_t i0, Fr* tree) {
  F8 l[G], r[G], h[G];
  ZKLA_FOR_G {
    l[g] = load_pack8(a, i0 + 8 * g);
    r[g] = F8{};
  }
  compress<G>(k, l, r, h);
  ZKLA_FOR_G store_fr(tree + i0 + 8 * g, 0xff, avx::from_mont(h[g]));
}

// Leaves 0 .. n-1 for n < 8 (one partial block; copied, so nothing beyond the arrays is read).
void leaves_small(const Keys8& k, const AccountsView& a, std::size_t n, Fr* tree) {
  alignas(64) uint64_t f[4][8] = {};
  for (std::size_t i = 0; i < n; i++) {
    f[0][i] = a.collateral[i];
    f[1][i] = a.size_abs[i];
    f[2][i] = a.entry_price[i];
    f[3][i] = a.id[i] | ((uint64_t)a.is_short[i] << 16);
  }
  __m512i x[4];
  for (int j = 0; j < 4; j++) x[j] = _mm512_load_si512(f[j]);
  F8 l[1] = {avx::to_mont(avx::from_u64x4(x))}, r[1] = {F8{}}, h[1];
  compress<1>(k, l, r, h);
  store_fr(tree, lanes(n), avx::from_mont(h[0]));
}

// Parents out[0 .. 8G-1] from children child[0 .. 16G-1]; with G = 1, only the first cnt parents (cnt <= 8).
template <int G>
void node_group(const Keys8& k, const Fr* child, Fr* out, std::size_t cnt = 8) {
  const __mmask8 m = lanes(cnt);
  F8 l[G], r[G], h[G];
  ZKLA_FOR_G {
    l[g] = avx::to_mont(load_fr(child + 16 * g, 2, m));
    r[g] = avx::to_mont(load_fr(child + 16 * g + 1, 2, m));
  }
  compress<G>(k, l, r, h);
  ZKLA_FOR_G store_fr(out + 8 * g, m, avx::from_mont(h[g]));
}

inline std::size_t min8(std::size_t r) { return r < 8 ? r : 8; }

}  // namespace

#ifndef ZKLA_AVX512_GROUPS
#define ZKLA_AVX512_GROUPS 2
#endif
constexpr int kG = ZKLA_AVX512_GROUPS;  // groups of 8 hashes per call (interleaved); see the README
static_assert(kG >= 1 && kG <= 8 && (kG & (kG - 1)) == 0, "groups: a power of two (calls must cover n exactly)");

void build_omp_avx512(const AccountsView& a, std::size_t n, Fr* t) {
  const Keys8& k = keys8();
  const int64_t nn = (int64_t)n, w = 8 * kG;  // hashes per call
#pragma omp parallel
  {
    if (nn >= w) {  // n is a power of two: calls of w leaves cover the leaves exactly
#pragma omp for schedule(static)
      for (int64_t b = 0; b < nn / w; b++) leaf_group<kG>(k, a, (std::size_t)(w * b), t);
    } else {
#pragma omp for schedule(static)
      for (int64_t b = 0; b < nn / 8; b++) leaf_group<1>(k, a, (std::size_t)(8 * b), t);
#pragma omp single
      if (nn < 8) leaves_small(k, a, (std::size_t)nn, t);
    }
    int64_t in = 0, out = nn;
    for (int64_t m = nn / 2; m > 0; m /= 2) {
      if (m >= w && m / w >= omp_get_num_threads()) {  // enough work for every thread: w per call
#pragma omp for schedule(static)
        for (int64_t b = 0; b < m / w; b++) node_group<kG>(k, t + in + 2 * w * b, t + out + w * b);
      } else {  // top levels: 8 per call, so more threads get work
#pragma omp for schedule(static)
        for (int64_t b = 0; b < (m + 7) / 8; b++)
          node_group<1>(k, t + in + 16 * b, t + out + 8 * b, min8((std::size_t)(m - 8 * b)));
      }
      in = out;  // every thread keeps its own copy of the level offsets
      out += m;
    }
  }
}

void fr_mul_avx512_batch(const Fr* a, const Fr* b, Fr* out, std::size_t count) {
  for (std::size_t i = 0; i < count; i += 8) {
    const __mmask8 m = lanes(count - i);
    // a*b = from_mont(to_mont(a) * to_mont(b)): exercises to_mont, mul and from_mont
    const F8 x = avx::to_mont(load_fr(a + i, 1, m)), y = avx::to_mont(load_fr(b + i, 1, m));
    store_fr(out + i, m, avx::from_mont(avx::mul(x, y)));
  }
}

void fr_add_avx512_batch(const Fr* a, const Fr* b, Fr* out, std::size_t count) {
  for (std::size_t i = 0; i < count; i += 8) {
    const __mmask8 m = lanes(count - i);
    store_fr(out + i, m, avx::add(load_fr(a + i, 1, m), load_fr(b + i, 1, m)));
  }
}

void poseidon2_compress_avx512_batch(const Fr* left, const Fr* right, Fr* out, std::size_t count) {
  const Keys8& k = keys8();
  for (std::size_t i = 0; i < count; i += 8) {
    const __mmask8 m = lanes(count - i);
    const F8 l = avx::to_mont(load_fr(left + i, 1, m)), r = avx::to_mont(load_fr(right + i, 1, m));
    F8 la[1] = {l}, ra[1] = {r}, h[1];
    compress<1>(k, la, ra, h);
    store_fr(out + i, m, avx::from_mont(h[0]));
  }
}

}  // namespace zkla::cpu::detail
