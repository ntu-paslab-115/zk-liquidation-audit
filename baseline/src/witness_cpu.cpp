// CPU witness generation (member 6). Output: byte-identical to member 2's gen_witness (witness/).
//
// Work per account: read 33 bytes (5 fields), check margin >= 0, write 160 bytes (5 elements x 32 bytes,
// big-endian; the values are < 2^64, so each element is 24 zero bytes then the 8-byte value). At 160
// bytes written per ~10 ns of arithmetic this is limited by memory bandwidth, not by computation.
//
// Health check: margin_scaled = L + sign * M - R with
//   L = collateral * 10^10                (< 2^98)
//   M = |size| * |price - entry| * 10^4   (< 2^142)
//   R = |size| * price * 500              (< 2^137)
// sign = +1 when the position gains (long and price >= entry, or short and price < entry), else -1.
// So healthy iff L + M >= R (gain) or L >= M + R (loss): unsigned 192-bit compares, no negative numbers.
// Member 2's margin.cuh computes the same value in 256-bit two's complement; the test compares both.
#include <omp.h>

#include <cstring>

#include "cpu_baseline.h"

namespace zkla::cpu {

namespace {

using u128 = unsigned __int128;

struct U192 {
  u128 lo;
  uint64_t hi;
};

// x * k for k < 2^32.
inline U192 mul_small(u128 x, uint64_t k) {
  const u128 a = (u128)(uint64_t)x * k;          // < 2^96
  const u128 b = (u128)(uint64_t)(x >> 64) * k;  // < 2^96, weight 2^64
  const u128 lo = a + (b << 64);
  return U192{lo, (uint64_t)(b >> 64) + (lo < a ? 1u : 0u)};
}

inline U192 add(const U192& x, const U192& y) {
  const u128 lo = x.lo + y.lo;
  return U192{lo, x.hi + y.hi + (lo < x.lo ? 1u : 0u)};
}

inline bool ge(const U192& x, const U192& y) { return x.hi != y.hi ? x.hi > y.hi : x.lo >= y.lo; }

inline bool healthy(uint64_t collateral, uint64_t size_abs, uint8_t is_short, uint64_t entry, uint64_t price) {
  const bool diff_neg = price < entry;
  const uint64_t diff = diff_neg ? entry - price : price - entry;
  const U192 L = {(u128)collateral * 10000000000ull, 0};
  const U192 M = mul_small((u128)size_abs * diff, 10000);
  const U192 R = mul_small((u128)size_abs * price, 500);
  const bool gain = diff_neg == (is_short != 0);
  return gain ? ge(add(L, M), R) : ge(L, add(M, R));
}

// One 32-byte big-endian element holding a 64-bit value.
inline void store_elem(uint8_t* p, uint64_t v) {
  const uint64_t zero = 0, be = __builtin_bswap64(v);
  std::memcpy(p, &zero, 8);
  std::memcpy(p + 8, &zero, 8);
  std::memcpy(p + 16, &zero, 8);
  std::memcpy(p + 24, &be, 8);
}

inline int write_account(const AccountsView& a, size_t i, uint64_t price, uint8_t* out) {
  const uint64_t coll = a.collateral[i], size = a.size_abs[i], entry = a.entry_price[i];
  const uint8_t sh = a.is_short[i];
  store_elem(out, a.id[i]);  // circuit field order: ID, Collateral, SizeAbs, IsShort, EntryPrice
  store_elem(out + 32, coll);
  store_elem(out + 64, size);
  store_elem(out + 96, sh);
  store_elem(out + 128, entry);
  return healthy(coll, size, sh, entry, price) ? 0 : 1;
}

inline void store_u32_be(uint8_t* p, uint32_t v) {
  p[0] = uint8_t(v >> 24);
  p[1] = uint8_t(v >> 16);
  p[2] = uint8_t(v >> 8);
  p[3] = uint8_t(v);
}

}  // namespace

const char* witness_variant_name(WitnessVariant v) {
  switch (v) {
    case WitnessVariant::Scalar: return "scalar";
    case WitnessVariant::Omp: return "omp";
  }
  return "?";
}

bool is_healthy_cpu(uint64_t collateral, uint64_t size_abs, uint8_t is_short, uint64_t entry_price, uint64_t price) {
  return healthy(collateral, size_abs, is_short, entry_price, price);
}

void witness_header_cpu(size_t n, uint8_t out[kWitnessHeaderBytes]) {
  store_u32_be(out, 3);
  store_u32_be(out + 4, uint32_t(5 * n));
  store_u32_be(out + 8, uint32_t(3 + 5 * n));
}

void fr_to_be32(const Fr& x, uint8_t out[32]) {
  for (int l = 0; l < 4; l++) {
    const uint64_t be = __builtin_bswap64(x.limb[3 - l]);
    std::memcpy(out + 8 * l, &be, 8);
  }
}

long long build_witness_cpu(const AccountsView& a, size_t n, uint64_t price, uint64_t block_number,
                            const uint8_t* root_be, uint8_t* body, WitnessVariant v) {
  if (n == 0 || !body || !a.id || !a.collateral || !a.size_abs || !a.entry_price || !a.is_short) return -1;
  if (root_be) std::memcpy(body, root_be, 32);
  else std::memset(body, 0, 32);
  store_elem(body + 32, price);
  store_elem(body + 64, block_number);
  uint8_t* acc = body + 96;

  long long bad = 0;
  if (v == WitnessVariant::Scalar) {
    for (size_t i = 0; i < n; i++) bad += write_account(a, i, price, acc + 160 * i);
  } else if (v == WitnessVariant::Omp) {
    const int64_t nn = (int64_t)n;
#pragma omp parallel for schedule(static) reduction(+ : bad)
    for (int64_t i = 0; i < nn; i++) bad += write_account(a, (size_t)i, price, acc + 160 * i);
  } else {
    return -1;
  }
  return bad;
}

}  // namespace zkla::cpu
