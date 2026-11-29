// Poseidon2 over BN254 Fr, width 2, x^5, 6 full + 50 partial rounds, on the CPU (Montgomery form).
//
// Spec (zk_interface.json notes):
//   Permutation: M_E on input; rounds 0-2 full; rounds 3-52 partial; rounds 53-55 full.
//   Full round:    add round key to both elements, x^5 on both, M_E.
//   Partial round: add round key to element 0, x^5 on element 0, M_I.
//   M_E = [[2,1],[1,2]], M_I = [[2,1],[1,3]].
//   Compress(left, right) = Permutation([left, right])[1] + right.
// Round keys: merkle_tree/params/poseidon2_bn254_w2.h (generated from the json, checked by ctest).
#pragma once

#include "fr64.h"

namespace zkla::cpu {

// Round keys in Montgomery form.
struct Poseidon2Keys {
  Fr full[6][2];  // [0..2] = rounds 0..2, [3..5] = rounds 53..55
  Fr partial[50];  // [i] = round 3 + i
};

// Converted once from the generated header; safe to call from several threads.
const Poseidon2Keys& poseidon2_keys();

namespace p2 {

inline Fr sbox(const Fr& x) {  // x^5 = (x^2)^2 * x: 3 multiplications
  const Fr x2 = fr::mul(x, x);
  const Fr x4 = fr::mul(x2, x2);
  return fr::mul(x4, x);
}

inline void m_e(Fr& a, Fr& b) {  // (2a + b, a + 2b)
  const Fr s = fr::add(a, b);
  a = fr::add(a, s);
  b = fr::add(b, s);
}

inline void m_i(Fr& a, Fr& b) {  // (2a + b, a + 3b)
  const Fr s = fr::add(a, b);
  a = fr::add(a, s);
  b = fr::add(fr::add(b, b), s);
}

inline void full_round(const Fr rk[2], Fr& a, Fr& b) {
  a = sbox(fr::add(a, rk[0]));
  b = sbox(fr::add(b, rk[1]));
  m_e(a, b);
}

inline void partial_round(const Fr& rk, Fr& a, Fr& b) {
  a = sbox(fr::add(a, rk));
  m_i(a, b);
}

inline void permute(const Poseidon2Keys& k, Fr& a, Fr& b) {
  m_e(a, b);
  for (int r = 0; r < 3; r++) full_round(k.full[r], a, b);
  for (int r = 0; r < 50; r++) partial_round(k.partial[r], a, b);
  for (int r = 3; r < 6; r++) full_round(k.full[r], a, b);
}

// Montgomery form in and out.
inline Fr compress(const Poseidon2Keys& k, const Fr& left, const Fr& right) {
  Fr a = left, b = right;
  permute(k, a, b);
  return fr::add(b, right);
}

}  // namespace p2
}  // namespace zkla::cpu
