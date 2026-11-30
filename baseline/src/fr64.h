// BN254 scalar field (Fr) on the CPU: 4 x 64-bit limbs, Montgomery multiplication (R = 2^256).
//
// Why 64-bit limbs (not merkle_tree/include/fr.cuh): fr.cuh uses 8 x 32-bit limbs because a GPU has
// a fast 32 x 32 -> 64 multiply. An x86-64 core has a 64 x 64 -> 128 multiply (mul/mulx), so 4 limbs
// need 16 multiplies per product instead of 64. Using the GPU layout on the CPU would make the
// baseline slower than it has to be, which is not a fair comparison.
//
// Values: every function takes and returns elements < p. "Montgomery form" of x is x * R mod p.
// add / sub work the same in both forms; mul expects both inputs in Montgomery form.
#pragma once

#include <cstdint>

#include "cpu_baseline.h"

namespace zkla::cpu::fr {

using u128 = unsigned __int128;

// p = 0x30644e72e131a029b85045b68181585d2833e84879b9709143e1f593f0000001 (zk_interface.json notes[0])
inline constexpr uint64_t P0 = 0x43e1f593f0000001ull;
inline constexpr uint64_t P1 = 0x2833e84879b97091ull;
inline constexpr uint64_t P2 = 0xb85045b68181585dull;
inline constexpr uint64_t P3 = 0x30644e72e131a029ull;
inline constexpr uint64_t INV = 0xc2e1f593efffffffull;  // -p^-1 mod 2^64
inline constexpr Fr R2 = {{0x1bb8e645ae216da7ull, 0x53fe3ab1e35c59e3ull, 0x8c49833d53bb8085ull, 0x0216d0b17f4e44a5ull}};
inline constexpr Fr ONE_MONT = {{0xac96341c4ffffffbull, 0x36fc76959f60cd29ull, 0x666ea36f7879462eull, 0x0e0a77c19a07df2full}};
inline constexpr Fr ZERO = {{0, 0, 0, 0}};

// r -= p if r >= p (branch-free). Requires r < 2p.
inline void cond_sub_p(Fr& r) {
  u128 d;
  uint64_t s0, s1, s2, s3, borrow;
  d = (u128)r.limb[0] - P0;
  s0 = (uint64_t)d;
  borrow = (uint64_t)(d >> 64) & 1;
  d = (u128)r.limb[1] - P1 - borrow;
  s1 = (uint64_t)d;
  borrow = (uint64_t)(d >> 64) & 1;
  d = (u128)r.limb[2] - P2 - borrow;
  s2 = (uint64_t)d;
  borrow = (uint64_t)(d >> 64) & 1;
  d = (u128)r.limb[3] - P3 - borrow;
  s3 = (uint64_t)d;
  borrow = (uint64_t)(d >> 64) & 1;
  const uint64_t keep = 0 - borrow;  // all ones: r < p, keep r; zero: take r - p
  r.limb[0] = (r.limb[0] & keep) | (s0 & ~keep);
  r.limb[1] = (r.limb[1] & keep) | (s1 & ~keep);
  r.limb[2] = (r.limb[2] & keep) | (s2 & ~keep);
  r.limb[3] = (r.limb[3] & keep) | (s3 & ~keep);
}

// (a + b) mod p. a, b < p < 2^254, so the sum fits in 256 bits.
inline Fr add(const Fr& a, const Fr& b) {
  Fr r;
  u128 c;
  c = (u128)a.limb[0] + b.limb[0];
  r.limb[0] = (uint64_t)c;
  c = (u128)a.limb[1] + b.limb[1] + (uint64_t)(c >> 64);
  r.limb[1] = (uint64_t)c;
  c = (u128)a.limb[2] + b.limb[2] + (uint64_t)(c >> 64);
  r.limb[2] = (uint64_t)c;
  c = (u128)a.limb[3] + b.limb[3] + (uint64_t)(c >> 64);
  r.limb[3] = (uint64_t)c;
  cond_sub_p(r);
  return r;
}

// (a - b) mod p.
inline Fr sub(const Fr& a, const Fr& b) {
  Fr r;
  u128 d;
  uint64_t borrow;
  d = (u128)a.limb[0] - b.limb[0];
  r.limb[0] = (uint64_t)d;
  borrow = (uint64_t)(d >> 64) & 1;
  d = (u128)a.limb[1] - b.limb[1] - borrow;
  r.limb[1] = (uint64_t)d;
  borrow = (uint64_t)(d >> 64) & 1;
  d = (u128)a.limb[2] - b.limb[2] - borrow;
  r.limb[2] = (uint64_t)d;
  borrow = (uint64_t)(d >> 64) & 1;
  d = (u128)a.limb[3] - b.limb[3] - borrow;
  r.limb[3] = (uint64_t)d;
  borrow = (uint64_t)(d >> 64) & 1;
  // went negative: add p back (mask = all ones when borrow)
  const uint64_t m = 0 - borrow;
  u128 c;
  c = (u128)r.limb[0] + (P0 & m);
  r.limb[0] = (uint64_t)c;
  c = (u128)r.limb[1] + (P1 & m) + (uint64_t)(c >> 64);
  r.limb[1] = (uint64_t)c;
  c = (u128)r.limb[2] + (P2 & m) + (uint64_t)(c >> 64);
  r.limb[2] = (uint64_t)c;
  r.limb[3] = r.limb[3] + (P3 & m) + (uint64_t)(c >> 64);
  return r;
}

// Montgomery product a * b * R^-1 mod p (CIOS, "no-carry" variant).
// The no-carry variant skips the 5th accumulator word; it is valid because the top limb of p
// (0x30644e72e131a029) is below 2^63 - 1, so the running sum never needs it. Result < 2p before the
// final conditional subtraction.
inline Fr mul(const Fr& a, const Fr& b) {
  uint64_t t0 = 0, t1 = 0, t2 = 0, t3 = 0;
  for (int i = 0; i < 4; i++) {
    const uint64_t bi = b.limb[i];
    u128 x;
    uint64_t A, C, m;
    x = (u128)a.limb[0] * bi + t0;
    t0 = (uint64_t)x;
    A = (uint64_t)(x >> 64);
    m = t0 * INV;
    x = (u128)m * P0 + t0;  // low word becomes 0 by construction
    C = (uint64_t)(x >> 64);
    x = (u128)a.limb[1] * bi + t1 + A;
    t1 = (uint64_t)x;
    A = (uint64_t)(x >> 64);
    x = (u128)m * P1 + t1 + C;
    t0 = (uint64_t)x;
    C = (uint64_t)(x >> 64);
    x = (u128)a.limb[2] * bi + t2 + A;
    t2 = (uint64_t)x;
    A = (uint64_t)(x >> 64);
    x = (u128)m * P2 + t2 + C;
    t1 = (uint64_t)x;
    C = (uint64_t)(x >> 64);
    x = (u128)a.limb[3] * bi + t3 + A;
    t3 = (uint64_t)x;
    A = (uint64_t)(x >> 64);
    x = (u128)m * P3 + t3 + C;
    t2 = (uint64_t)x;
    C = (uint64_t)(x >> 64);
    t3 = C + A;
  }
  Fr r = {{t0, t1, t2, t3}};
  cond_sub_p(r);
  return r;
}

inline Fr to_mont(const Fr& a) { return mul(a, R2); }                 // a * R mod p
inline Fr from_mont(const Fr& a) { return mul(a, Fr{{1, 0, 0, 0}}); }  // a * R^-1 mod p

inline bool eq(const Fr& a, const Fr& b) {
  return a.limb[0] == b.limb[0] && a.limb[1] == b.limb[1] && a.limb[2] == b.limb[2] && a.limb[3] == b.limb[3];
}

}  // namespace zkla::cpu::fr
