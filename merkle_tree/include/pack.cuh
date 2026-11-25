// Leaf encoding (spec: zk_interface.json notes):
//   pack = collateral | size_abs << 64 | entry_price << 128 | id << 192 | is_short << 208
// Each field starts on a 64-bit limb boundary except is_short, so in 4 x 64-bit limbs:
//   limb 0 = collateral, limb 1 = size_abs, limb 2 = entry_price, limb 3 = id | is_short << 16
// (208 = 192 + 16). pack < 2^209 < p, so it is already a valid field element: no reduction.
#pragma once
#include "fr.cuh"
#include "merkle.h"

// Returns pack in standard form (convert with fr_to_mont before hashing).
FR_HD fr_t account_pack(const Account& a) {
  uint64_t v[4] = {a.collateral, a.size_abs, a.entry_price, (uint64_t)a.id | ((uint64_t)a.is_short << 16)};
  return fr_from_u64x4(v);
}
