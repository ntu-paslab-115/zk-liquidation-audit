// BN254 scalar field Fr: p = 0x30644e72e131a029b85045b68181585d2833e84879b9709143e1f593f0000001.
//
// Representation inside this module (kernels):
//   fr_t = 8 x uint32_t limbs, little-endian (w[0] = least significant 32 bits),
//   value kept fully reduced (< p).
//   Arithmetic functions work on the *Montgomery form* a~ = a * R mod p with R = 2^256:
//     add/sub are the same as in standard form, and mont_mul(a~, b~) = (a*b)~.
// Hand-off format between modules is different (standard form, 4 x uint64_t): use
//   fr_from_u64x4 / fr_to_u64x4 for the limb layout and fr_to_mont / fr_from_mont for the form.
//
// Why 32-bit limbs: GPUs multiply 32x32 -> 64 bits natively; 64-bit multiplication is emulated
// with several 32-bit instructions. This first version is plain C++ (the compiler turns the
// uint64_t products into mul.lo / mul.hi); hand-written PTX carry chains are a later optimization.
//
// Everything is __host__ __device__ so the same code can be checked on the CPU in tests.
// Written from the textbook algorithms (no third-party code): CIOS Montgomery multiplication from
// C. K. Koc, T. Acar, B. S. Kaliski, "Analyzing and Comparing Montgomery Multiplication
// Algorithms", IEEE Micro 16(3), 1996.
#pragma once
#include <stdint.h>

#define FR_HD __host__ __device__ inline

#define FR_LIMBS 8

struct fr_t {
  uint32_t w[FR_LIMBS];
};

// ---- constants (checked against Python big integers in tests/test_fr.cu) -----------------------
// Written as initializer macros so they can be used from both host and device code; the compiler
// folds them into immediates.
// p
#define FR_P_INIT {{0xf0000001u, 0x43e1f593u, 0x79b97091u, 0x2833e848u, \
                    0x8181585du, 0xb85045b6u, 0xe131a029u, 0x30644e72u}}
// R^2 mod p, used to convert into Montgomery form: mont_mul(a, R^2) = a * R mod p
#define FR_R2_INIT {{0xae216da7u, 0x1bb8e645u, 0xe35c59e3u, 0x53fe3ab1u, \
                     0x53bb8085u, 0x8c49833du, 0x7f4e44a5u, 0x0216d0b1u}}
// R mod p = Montgomery form of 1
#define FR_ONE_MONT_INIT {{0x4ffffffbu, 0xac96341cu, 0x9f60cd29u, 0x36fc7695u, \
                           0x7879462eu, 0x666ea36fu, 0x9a07df2fu, 0x0e0a77c1u}}
// -p^{-1} mod 2^32
#define FR_PINV 0xefffffffu

FR_HD fr_t fr_zero() {
  fr_t r = {{0, 0, 0, 0, 0, 0, 0, 0}};
  return r;
}

FR_HD fr_t fr_one_mont() {
  const fr_t r = FR_ONE_MONT_INIT;
  return r;
}

FR_HD bool fr_eq(const fr_t& a, const fr_t& b) {
  uint32_t d = 0;
  for (int i = 0; i < FR_LIMBS; i++) d |= a.w[i] ^ b.w[i];
  return d == 0;
}

// ---- helpers: 256-bit add / subtract with carry ------------------------------------------------
// r = a + b, returns the carry out of bit 256.
FR_HD uint32_t fr_add_raw(fr_t& r, const fr_t& a, const fr_t& b) {
  uint64_t c = 0;
  for (int i = 0; i < FR_LIMBS; i++) {
    c += (uint64_t)a.w[i] + b.w[i];
    r.w[i] = (uint32_t)c;
    c >>= 32;
  }
  return (uint32_t)c;
}

// r = a - b, returns 1 if it borrowed (a < b).
FR_HD uint32_t fr_sub_raw(fr_t& r, const fr_t& a, const fr_t& b) {
  uint32_t borrow = 0;
  for (int i = 0; i < FR_LIMBS; i++) {
    uint64_t d = (uint64_t)a.w[i] - b.w[i] - borrow;
    r.w[i] = (uint32_t)d;
    borrow = (uint32_t)(d >> 63);  // 1 if the subtraction wrapped below 0
  }
  return borrow;
}

// If a >= p, subtract p. Keeps values in [0, p) when the input is in [0, 2p).
// Computing a - p unconditionally and selecting afterwards (instead of comparing first) keeps all
// threads of a warp on the same instruction path.
FR_HD fr_t fr_reduce_once(const fr_t& a) {
  const fr_t P = FR_P_INIT;
  fr_t s;
  uint32_t borrow = fr_sub_raw(s, a, P);
  return borrow ? a : s;
}

// ---- field operations (inputs must be < p; outputs are < p) ------------------------------------
// a + b mod p. a + b < 2p < 2^255, so the 256-bit sum never overflows.
FR_HD fr_t fr_add(const fr_t& a, const fr_t& b) {
  fr_t s;
  fr_add_raw(s, a, b);
  return fr_reduce_once(s);
}

// a - b mod p: if it borrowed, the true result is negative, so add p back.
FR_HD fr_t fr_sub(const fr_t& a, const fr_t& b) {
  const fr_t P = FR_P_INIT;
  fr_t d;
  uint32_t borrow = fr_sub_raw(d, a, b);
  fr_t d_plus_p;
  fr_add_raw(d_plus_p, d, P);  // carry out is ignored on purpose: the sum wraps back to [0, p)
  return borrow ? d_plus_p : d;
}

// 2a mod p
FR_HD fr_t fr_double(const fr_t& a) { return fr_add(a, a); }

// Montgomery multiplication: returns a * b * R^{-1} mod p (CIOS: Coarsely Integrated Operand
// Scanning). Each outer iteration i
//   1. adds a * b.w[i] into the accumulator t, then
//   2. adds m * p, with m chosen so that the lowest limb becomes 0, and shifts t right by 32 bits.
// After 8 iterations we have divided by 2^256 = R exactly. Since p < R/4, t stays < 2p, so one
// conditional subtraction gives a fully reduced result.
FR_HD fr_t fr_mont_mul(const fr_t& a, const fr_t& b) {
  const fr_t P = FR_P_INIT;
  uint32_t t[FR_LIMBS + 2] = {0};

  for (int i = 0; i < FR_LIMBS; i++) {
    // 1. t += a * b.w[i]
    uint64_t c = 0;
    for (int j = 0; j < FR_LIMBS; j++) {
      c += (uint64_t)a.w[j] * b.w[i] + t[j];
      t[j] = (uint32_t)c;
      c >>= 32;
    }
    c += t[FR_LIMBS];
    t[FR_LIMBS] = (uint32_t)c;
    t[FR_LIMBS + 1] = (uint32_t)(c >> 32);

    // 2. m = t[0] * (-p^{-1}) mod 2^32, so t[0] + m * p[0] = 0 mod 2^32; then t = (t + m*p) >> 32
    uint32_t m = t[0] * FR_PINV;
    c = ((uint64_t)m * P.w[0] + t[0]) >> 32;  // low 32 bits are 0 by construction
    for (int j = 1; j < FR_LIMBS; j++) {
      c += (uint64_t)m * P.w[j] + t[j];
      t[j - 1] = (uint32_t)c;
      c >>= 32;
    }
    c += t[FR_LIMBS];
    t[FR_LIMBS - 1] = (uint32_t)c;
    t[FR_LIMBS] = t[FR_LIMBS + 1] + (uint32_t)(c >> 32);
  }

  // t < 2p < 2^256, so t[FR_LIMBS] is 0 here.
  fr_t r;
  for (int i = 0; i < FR_LIMBS; i++) r.w[i] = t[i];
  return fr_reduce_once(r);
}

FR_HD fr_t fr_mont_sqr(const fr_t& a) { return fr_mont_mul(a, a); }

// ---- form conversions --------------------------------------------------------------------------
// standard a -> Montgomery a*R: mont_mul(a, R^2) = a * R^2 * R^{-1} = a * R
FR_HD fr_t fr_to_mont(const fr_t& a) {
  const fr_t R2 = FR_R2_INIT;
  return fr_mont_mul(a, R2);
}

// Montgomery a*R -> standard a: mont_mul(a*R, 1) = a
FR_HD fr_t fr_from_mont(const fr_t& a) {
  fr_t one = fr_zero();
  one.w[0] = 1;
  return fr_mont_mul(a, one);
}

// ---- limb layout conversions (hand-off format: 4 x uint64_t little-endian) ---------------------
FR_HD fr_t fr_from_u64x4(const uint64_t v[4]) {
  fr_t r;
  for (int i = 0; i < 4; i++) {
    r.w[2 * i] = (uint32_t)v[i];
    r.w[2 * i + 1] = (uint32_t)(v[i] >> 32);
  }
  return r;
}

FR_HD void fr_to_u64x4(const fr_t& a, uint64_t v[4]) {
  for (int i = 0; i < 4; i++) v[i] = (uint64_t)a.w[2 * i] | ((uint64_t)a.w[2 * i + 1] << 32);
}
