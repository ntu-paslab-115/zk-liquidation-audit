// Internal: entry points of src/merkle_avx512.cpp, the only file compiled with AVX-512 flags.
// Call them only after cpu_has_avx512_ifma() returned true (merkle_cpu.cpp does).
#pragma once

#include <cstddef>

#include "cpu_baseline.h"

namespace zkla::cpu::detail {

// n: power of two <= 2^16 (checked by the caller). Writes the whole tree in standard form.
void build_omp_avx512(const AccountsView& accounts, std::size_t n, Fr* tree);

// Standard form in and out, any count (tests).
void fr_mul_avx512_batch(const Fr* a, const Fr* b, Fr* out, std::size_t count);
void fr_add_avx512_batch(const Fr* a, const Fr* b, Fr* out, std::size_t count);
void poseidon2_compress_avx512_batch(const Fr* left, const Fr* right, Fr* out, std::size_t count);

}  // namespace zkla::cpu::detail
