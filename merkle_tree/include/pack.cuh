// Leaf encoding (spec: zk_interface.json notes):
//   pack = collateral | size_abs << 64 | entry_price << 128 | id << 192 | is_short << 208
// Each field starts on a 64-bit limb boundary except is_short, so in 4 x 64-bit limbs:
//   limb 0 = collateral, limb 1 = size_abs, limb 2 = entry_price, limb 3 = id | is_short << 16
// (208 = 192 + 16). pack < 2^209 < p, so it is already a valid field element: no reduction.
#pragma once
#include "fr.cuh"
#include "merkle.h"

// Returns pack in standard form (convert with fr_to_mont before hashing). Needs id < 2^16 and
// is_short in {0, 1} (spec limits), otherwise the two fields overlap in limb 3.
FR_HD fr_t account_pack_fields(uint64_t collateral, uint64_t size_abs, uint64_t entry_price, uint64_t id,
                               uint64_t is_short) {
  uint64_t v[4] = {collateral, size_abs, entry_price, id | (is_short << 16)};
  return fr_from_u64x4(v);
}

FR_HD fr_t account_pack(const Account& a) {
  return account_pack_fields(a.collateral, a.size_abs, a.entry_price, a.id, a.is_short);
}

// SoA layout (member 2's): account i is element i of every array.
FR_HD fr_t account_pack_soa(const MerkleAccountsSoA& s, uint32_t i) {
  return account_pack_fields(s.collateral[i], s.size_abs[i], s.entry_price[i], s.id[i], s.is_short[i]);
}
