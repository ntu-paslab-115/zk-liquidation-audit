// Poseidon2 over BN254 Fr, width 2 (spec: interfaces/zk_interface.json, "notes" and "params").
//
//   permutation([x0, x1]):
//     [x0, x1] = M_E * [x0, x1]
//     rounds  0.. 2  full:    x0 += rc0, x1 += rc1; x0 = x0^5, x1 = x1^5; [x0, x1] = M_E * [x0, x1]
//     rounds  3..52  partial: x0 += rc;             x0 = x0^5;            [x0, x1] = M_I * [x0, x1]
//     rounds 53..55  full     (as above)
//   M_E = [[2,1],[1,2]], M_I = [[2,1],[1,3]]
//   compress(left, right) = permutation([left, right])[1] + right
//
// All fr_t values here are in Montgomery form (see fr.cuh): callers convert with fr_to_mont /
// fr_from_mont at the module boundary, so the 56 rounds never pay for conversions.
//
// Round keys live in __constant__ memory: in every round all threads of a warp read the same key,
// which the constant cache broadcasts to the whole warp in one access. They are initialized at
// compile time from params/poseidon2_bn254_w2.h, so there is no runtime upload and every GPU in a
// multi-GPU process sees them without per-device setup. Host code (tests) uses a normal const copy.
#pragma once
#include "fr.cuh"
#include "../params/poseidon2_bn254_w2.h"

static __constant__ fr_t POSEIDON2_D_RC_FULL[POSEIDON2_FULL_ROUNDS][2] = POSEIDON2_RC_FULL_MONT_INIT;
static __constant__ fr_t POSEIDON2_D_RC_PARTIAL[POSEIDON2_PARTIAL_ROUNDS] = POSEIDON2_RC_PARTIAL_MONT_INIT;
static const fr_t POSEIDON2_H_RC_FULL[POSEIDON2_FULL_ROUNDS][2] = POSEIDON2_RC_FULL_MONT_INIT;
static const fr_t POSEIDON2_H_RC_PARTIAL[POSEIDON2_PARTIAL_ROUNDS] = POSEIDON2_RC_PARTIAL_MONT_INIT;

// Select the device or host copy of the keys at compile time.
#ifdef __CUDA_ARCH__
#define P2_RC_FULL POSEIDON2_D_RC_FULL
#define P2_RC_PARTIAL POSEIDON2_D_RC_PARTIAL
#else
#define P2_RC_FULL POSEIDON2_H_RC_FULL
#define P2_RC_PARTIAL POSEIDON2_H_RC_PARTIAL
#endif

// x^5 = x * (x^2)^2: 3 multiplications.
FR_HD fr_t poseidon2_sbox(const fr_t& x) {
  fr_t x2 = fr_mont_sqr(x);
  fr_t x4 = fr_mont_sqr(x2);
  return fr_mont_mul(x4, x);
}

// M_E * [x0, x1] = [2*x0 + x1, x0 + 2*x1] = [s + x0, s + x1] with s = x0 + x1 (additions only).
FR_HD void poseidon2_mat_external(fr_t& x0, fr_t& x1) {
  fr_t s = fr_add(x0, x1);
  x0 = fr_add(s, x0);
  x1 = fr_add(s, x1);
}

// M_I * [x0, x1] = [2*x0 + x1, x0 + 3*x1] = [s + x0, s + 2*x1] with s = x0 + x1.
FR_HD void poseidon2_mat_internal(fr_t& x0, fr_t& x1) {
  fr_t s = fr_add(x0, x1);
  x0 = fr_add(s, x0);
  x1 = fr_add(s, fr_double(x1));
}

FR_HD void poseidon2_full_round(fr_t& x0, fr_t& x1, int r) {  // r = index into the full-round keys
  x0 = poseidon2_sbox(fr_add(x0, P2_RC_FULL[r][0]));
  x1 = poseidon2_sbox(fr_add(x1, P2_RC_FULL[r][1]));
  poseidon2_mat_external(x0, x1);
}

FR_HD void poseidon2_partial_round(fr_t& x0, fr_t& x1, int r) {  // r = index into the partial-round keys
  x0 = poseidon2_sbox(fr_add(x0, P2_RC_PARTIAL[r]));
  poseidon2_mat_internal(x0, x1);
}

// In-place permutation of the state [x0, x1] (Montgomery form).
FR_HD void poseidon2_permute(fr_t& x0, fr_t& x1) {
  poseidon2_mat_external(x0, x1);
  for (int r = 0; r < POSEIDON2_HALF_FULL_ROUNDS; r++) poseidon2_full_round(x0, x1, r);
  for (int r = 0; r < POSEIDON2_PARTIAL_ROUNDS; r++) poseidon2_partial_round(x0, x1, r);
  for (int r = POSEIDON2_HALF_FULL_ROUNDS; r < POSEIDON2_FULL_ROUNDS; r++) poseidon2_full_round(x0, x1, r);
}

// 2-to-1 compression used for leaves (right = 0) and internal nodes (Montgomery form).
FR_HD fr_t poseidon2_compress(const fr_t& left, const fr_t& right) {
  fr_t x0 = left, x1 = right;
  poseidon2_permute(x0, x1);
  return fr_add(x1, right);
}
