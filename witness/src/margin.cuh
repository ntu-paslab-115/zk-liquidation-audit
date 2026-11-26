// Margin / health check shared by the GPU kernel and the CPU reference.
//
// margin = (collateral*10^6 + size*(price-entry))*10000 - |size|*price*500, size signed.
// healthy iff margin >= 0  (zkc.Margin; circuit additionally requires margin < 2^144,
// which always holds for inputs < 2^64).
//
// Intermediate values reach ~2^143, so we use 256-bit two's-complement arithmetic
// (4 x 64-bit limbs, little-endian limb order).
#pragma once

#include <cstdint>

#ifdef __CUDACC__
#define ZKLA_HD __host__ __device__ __forceinline__
#else
#define ZKLA_HD inline
#endif

namespace zkla {

constexpr uint64_t kScale = 1000000; // 10^6
constexpr uint64_t kBpsDen = 10000;
constexpr uint64_t kBps = 500;

struct I256 {
  uint64_t w[4];
};

ZKLA_HD I256 i256_from_u128(unsigned __int128 v)
{
  return I256{{uint64_t(v), uint64_t(v >> 64), 0, 0}};
}

ZKLA_HD I256 i256_add(const I256& a, const I256& b)
{
  I256 r;
  unsigned __int128 c = 0;
#pragma unroll
  for (int i = 0; i < 4; ++i) {
    c += (unsigned __int128)a.w[i] + b.w[i];
    r.w[i] = uint64_t(c);
    c >>= 64;
  }
  return r;
}

ZKLA_HD I256 i256_neg(const I256& a)
{
  I256 r;
  unsigned __int128 c = 1;
#pragma unroll
  for (int i = 0; i < 4; ++i) {
    c += (uint64_t)~a.w[i];
    r.w[i] = uint64_t(c);
    c >>= 64;
  }
  return r;
}

// Multiply by a small unsigned constant (mod 2^256, sign-preserving for in-range values).
ZKLA_HD I256 i256_mul_u64(const I256& a, uint64_t m)
{
  I256 r;
  unsigned __int128 c = 0;
#pragma unroll
  for (int i = 0; i < 4; ++i) {
    c += (unsigned __int128)a.w[i] * m;
    r.w[i] = uint64_t(c);
    c >>= 64;
  }
  return r;
}

ZKLA_HD bool i256_is_negative(const I256& a) { return (a.w[3] >> 63) != 0; }

ZKLA_HD I256 margin_scaled(uint64_t collateral, uint64_t size_abs, uint8_t is_short, uint64_t entry, uint64_t price)
{
  // equity = collateral*10^6 + size_signed*(price - entry)
  const bool diff_neg = price < entry;
  const uint64_t diff_abs = diff_neg ? entry - price : price - entry;
  I256 pnl = i256_from_u128((unsigned __int128)size_abs * diff_abs);
  if (diff_neg != (is_short != 0)) pnl = i256_neg(pnl);
  I256 equity = i256_add(i256_from_u128((unsigned __int128)collateral * kScale), pnl);

  // maint = |size| * price * 500   (< 2^137)
  I256 maint = i256_mul_u64(i256_from_u128((unsigned __int128)size_abs * price), kBps);
  return i256_add(i256_mul_u64(equity, kBpsDen), i256_neg(maint));
}

ZKLA_HD bool is_healthy(uint64_t collateral, uint64_t size_abs, uint8_t is_short, uint64_t entry, uint64_t price)
{
  return !i256_is_negative(margin_scaled(collateral, size_abs, is_short, entry, price));
}

} // namespace zkla
