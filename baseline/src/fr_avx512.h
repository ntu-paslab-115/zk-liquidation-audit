// BN254 scalar field (Fr), 8 elements at a time with AVX-512 IFMA (member 6).
//
// Include only from files compiled with -mavx512f -mavx512ifma (src/merkle_avx512.cpp); the library checks
// at run time that the CPU has the instructions before calling into that file.
//
// Representation: radix 2^52, 5 limbs (5 x 52 = 260 bits >= 254). An F8 holds 8 elements, one per 64-bit
// lane: l[j] lane k = limb j of element k. Montgomery form with R = 2^260: x is stored as x * 2^260 mod p.
//
// Why 52-bit limbs: the IFMA instructions vpmadd52luq / vpmadd52huq multiply the low 52 bits of each of the
// 8 lanes of two vectors (52 x 52 -> 104 bits) and add the low or the high 52 bits of the product to a 64-bit
// accumulator. One instruction does 8 multiplications; the 12 spare bits of every accumulator absorb the
// carries, which are propagated once at the end of a multiplication instead of after every product.
//
// Values: every function takes and returns elements < p with every limb < 2^52 ("normalized"); IFMA reads
// only the low 52 bits of its multiplicands, so a limb >= 2^52 would give a wrong product.
#pragma once

#include <immintrin.h>

#include <cstdint>

namespace zkla::cpu::avx {

// Forced inlining: an F8 is 5 vector registers; a call would pass it through memory.
#define ZKLA_AVX_AI [[gnu::always_inline]] inline

struct F8 {
  __m512i l[5];
};

inline constexpr uint64_t M52 = 0xfffffffffffffull;  // 2^52 - 1
// p in 52-bit limbs, little-endian (p = 0x30644e72e131a029b85045b68181585d2833e84879b9709143e1f593f0000001)
inline constexpr uint64_t P[5] = {0x1f593f0000001ull, 0x4879b9709143eull, 0x181585d2833e8ull, 0xa029b85045b68ull,
                                  0x30644e72e131ull};
inline constexpr uint64_t P2[5] = {0x3eb27e0000002ull, 0x90f372e12287cull, 0x302b0ba5067d0ull, 0x405370a08b6d0ull,
                                   0x60c89ce5c263ull};  // 2p
inline constexpr uint64_t PINV = 0x1f593efffffffull;  // -p^-1 mod 2^52
// R^2 mod p = 2^520 mod p (to_mont)
inline constexpr uint64_t R2[5] = {0xb852d16da6f5ull, 0xc621620cddce3ull, 0xaf1b95343ffb6ull, 0xc3c15e103e7c2ull,
                                   0x281528fa122ull};

ZKLA_AVX_AI __m512i bc(uint64_t x) { return _mm512_set1_epi64((long long)x); }

ZKLA_AVX_AI F8 broadcast(const uint64_t x[5]) { return F8{{bc(x[0]), bc(x[1]), bc(x[2]), bc(x[3]), bc(x[4])}}; }

// Carry propagation: afterwards limbs 0..3 are < 2^52 (limb 4 holds the rest).
ZKLA_AVX_AI void normalize(F8& x) {
  const __m512i m = bc(M52);
#pragma GCC unroll 4
  for (int j = 0; j < 4; j++) {
    x.l[j + 1] = _mm512_add_epi64(x.l[j + 1], _mm512_srli_epi64(x.l[j], 52));
    x.l[j] = _mm512_and_si512(x.l[j], m);
  }
}

// x - c in the lanes where x >= c (branch-free, per lane); c = p or 2p. Requires x < 2c, normalized.
ZKLA_AVX_AI F8 cond_sub(const F8& x, const uint64_t (&c)[5]) {
  const __m512i m = bc(M52);
  F8 d;
  __m512i borrow = _mm512_setzero_si512();  // 0 or -1
#pragma GCC unroll 5
  for (int j = 0; j < 5; j++) {
    const __m512i t = _mm512_add_epi64(_mm512_sub_epi64(x.l[j], bc(c[j])), borrow);
    borrow = _mm512_srai_epi64(t, 52);  // limbs < 2^52, so t >= -2^52 and the shift gives 0 or -1
    d.l[j] = _mm512_and_si512(t, m);
  }
  const __mmask8 ge = _mm512_cmpeq_epi64_mask(borrow, _mm512_setzero_si512());  // no final borrow: x >= p
  F8 r;
#pragma GCC unroll 5
  for (int j = 0; j < 5; j++) r.l[j] = _mm512_mask_blend_epi64(ge, x.l[j], d.l[j]);
  return r;
}

ZKLA_AVX_AI F8 cond_sub_p(const F8& x) { return cond_sub(x, P); }

// x mod p for x < 4p, normalized (two conditional subtractions: 2p, then p).
ZKLA_AVX_AI F8 reduce_4p(const F8& x) { return cond_sub(cond_sub(x, P2), P); }

// Limb-wise sum without carries or reduction: the value is a + b, but limbs can reach 2^53 and more.
// Only for sums that are normalized (and, if needed, reduced) before any multiplication or comparison.
ZKLA_AVX_AI F8 add_lazy(const F8& a, const F8& b) {
  F8 s;
#pragma GCC unroll 5
  for (int j = 0; j < 5; j++) s.l[j] = _mm512_add_epi64(a.l[j], b.l[j]);
  return s;
}

// (a + b) mod p, lane by lane.
ZKLA_AVX_AI F8 add(const F8& a, const F8& b) {
  F8 s;
#pragma GCC unroll 5
  for (int j = 0; j < 5; j++) s.l[j] = _mm512_add_epi64(a.l[j], b.l[j]);
  normalize(s);
  return cond_sub_p(s);
}

// Montgomery product a * b * 2^-260 mod p, lane by lane (operand scanning, one limb of b per step).
// Step i adds a * b_i (5 low and 5 high halves), then m * p with m = t0 * (-p^-1) mod 2^52, which makes
// the lowest 52 bits zero, and drops that limb. Accumulators stay < 2^58 (at most 20 additions of < 2^52 per
// slot), so no carry is propagated inside the loop.
//
// mul_lazy: no final subtraction. Inputs normalized and < 8p (any such value, not only < p). Result
// < a * b / 2^260 + p, normalized; since p < 2^254, p / 2^260 < 2^-6, so the result is < 2p (< 64 p^2 / 2^260
// + p), and much closer to p for small inputs: a, b < 2p gives < p * (1 + 2^-4).
// mul: the same plus one conditional subtraction; requires a * b / 2^260 + p < 2p, result < p.
ZKLA_AVX_AI F8 mul_lazy(const F8& a, const F8& b) {
  const __m512i z = _mm512_setzero_si512();
  const __m512i pinv = bc(PINV);
  __m512i t0 = z, t1 = z, t2 = z, t3 = z, t4 = z, t5 = z;
#pragma GCC unroll 5
  for (int i = 0; i < 5; i++) {
    const __m512i bi = b.l[i];
    t0 = _mm512_madd52lo_epu64(t0, a.l[0], bi);
    t1 = _mm512_madd52hi_epu64(t1, a.l[0], bi);
    t1 = _mm512_madd52lo_epu64(t1, a.l[1], bi);
    t2 = _mm512_madd52hi_epu64(t2, a.l[1], bi);
    t2 = _mm512_madd52lo_epu64(t2, a.l[2], bi);
    t3 = _mm512_madd52hi_epu64(t3, a.l[2], bi);
    t3 = _mm512_madd52lo_epu64(t3, a.l[3], bi);
    t4 = _mm512_madd52hi_epu64(t4, a.l[3], bi);
    t4 = _mm512_madd52lo_epu64(t4, a.l[4], bi);
    t5 = _mm512_madd52hi_epu64(t5, a.l[4], bi);

    const __m512i m = _mm512_madd52lo_epu64(z, t0, pinv);  // low 52 bits of t0 * pinv
    t0 = _mm512_madd52lo_epu64(t0, bc(P[0]), m);  // low 52 bits of t0 become 0
    t1 = _mm512_madd52hi_epu64(t1, bc(P[0]), m);
    t1 = _mm512_madd52lo_epu64(t1, bc(P[1]), m);
    t2 = _mm512_madd52hi_epu64(t2, bc(P[1]), m);
    t2 = _mm512_madd52lo_epu64(t2, bc(P[2]), m);
    t3 = _mm512_madd52hi_epu64(t3, bc(P[2]), m);
    t3 = _mm512_madd52lo_epu64(t3, bc(P[3]), m);
    t4 = _mm512_madd52hi_epu64(t4, bc(P[3]), m);
    t4 = _mm512_madd52lo_epu64(t4, bc(P[4]), m);
    t5 = _mm512_madd52hi_epu64(t5, bc(P[4]), m);

    t0 = _mm512_add_epi64(t1, _mm512_srli_epi64(t0, 52));  // divide by 2^52: shift the limbs down
    t1 = t2;
    t2 = t3;
    t3 = t4;
    t4 = t5;
    t5 = z;
  }
  F8 r = {{t0, t1, t2, t3, t4}};
  normalize(r);
  return r;
}

ZKLA_AVX_AI F8 mul(const F8& a, const F8& b) { return cond_sub_p(mul_lazy(a, b)); }

ZKLA_AVX_AI F8 to_mont(const F8& a) { return mul(a, broadcast(R2)); }  // a * 2^260 mod p

ZKLA_AVX_AI F8 from_mont(const F8& a) {  // a * 2^-260 mod p
  const __m512i z = _mm512_setzero_si512();
  return mul(a, F8{{bc(1), z, z, z, z}});
}

// Between 4 x 64-bit limbs (x[0] = bits 0..63) and 5 x 52-bit limbs, 8 lanes. Values < 2^256.
ZKLA_AVX_AI F8 from_u64x4(const __m512i x[4]) {
  const __m512i m = bc(M52);
  F8 r;
  r.l[0] = _mm512_and_si512(x[0], m);
  r.l[1] = _mm512_and_si512(_mm512_or_si512(_mm512_srli_epi64(x[0], 52), _mm512_slli_epi64(x[1], 12)), m);
  r.l[2] = _mm512_and_si512(_mm512_or_si512(_mm512_srli_epi64(x[1], 40), _mm512_slli_epi64(x[2], 24)), m);
  r.l[3] = _mm512_and_si512(_mm512_or_si512(_mm512_srli_epi64(x[2], 28), _mm512_slli_epi64(x[3], 36)), m);
  r.l[4] = _mm512_srli_epi64(x[3], 16);
  return r;
}

ZKLA_AVX_AI void to_u64x4(const F8& a, __m512i x[4]) {  // a normalized, < 2^256
  x[0] = _mm512_or_si512(a.l[0], _mm512_slli_epi64(a.l[1], 52));
  x[1] = _mm512_or_si512(_mm512_srli_epi64(a.l[1], 12), _mm512_slli_epi64(a.l[2], 40));
  x[2] = _mm512_or_si512(_mm512_srli_epi64(a.l[2], 24), _mm512_slli_epi64(a.l[3], 28));
  x[3] = _mm512_or_si512(_mm512_srli_epi64(a.l[3], 36), _mm512_slli_epi64(a.l[4], 16));
}

}  // namespace zkla::cpu::avx
