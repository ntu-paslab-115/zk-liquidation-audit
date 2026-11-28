// CPU baseline (member 6): Poseidon2 Merkle tree and witness generation on the CPU.
//
// Merkle tree: same spec as the GPU module (interfaces/zk_interface.json) and the same output: 2n - 1
// nodes, leaves first, root last, every node in standard form, 4 x uint64_t little-endian limbs (identical
// to `Fr` in merkle_tree/include/merkle.h, so trees can be compared with memcmp).
// Witness: the same bytes as member 2's gen_witness (witness/include/witness.h).
//
// No CUDA: this header and the library only need a C++17 compiler with OpenMP.
#pragma once

#include <cstddef>
#include <cstdint>

namespace zkla::cpu {

// One BN254 field element: 4 x uint64_t, little-endian (limb[0] = least significant 64 bits).
// The public functions below use standard form; the library uses Montgomery form internally.
struct Fr {
  uint64_t limb[4];
};

// Accounts in host memory, one array per field (SoA): the layout of member 2's zkla::AccountsHost
// (witness/include/witness.h) and of MerkleAccountsSoA. Element i of every array is account i.
// Required (not checked, as in build_merkle_soa): padded to n, id[i] == i < 2^16, is_short[i] is 0 or 1.
struct AccountsView {
  const uint64_t* id;
  const uint64_t* collateral;
  const uint64_t* size_abs;
  const uint64_t* entry_price;
  const uint8_t* is_short;
};

enum class MerkleVariant {
  Scalar,  // one thread, no OpenMP: the sequential reference point
  Omp,     // OpenMP: every tree level is a parallel loop (threads: OMP_NUM_THREADS / omp_set_num_threads)
};
const char* merkle_variant_name(MerkleVariant v);  // "scalar", "omp" (CSV names)

// Return codes: same values as MERKLE_OK / MERKLE_ERR_INVALID in merkle.h.
enum { CPU_OK = 0, CPU_ERR_INVALID = 3 };

// Builds the whole tree. n: power of two, 1 <= n <= 2^16. tree: 2n - 1 elements, allocated by the caller.
// Synchronous; allocates nothing. Returns CPU_ERR_INVALID for a bad n or null pointers.
int build_merkle_cpu(const AccountsView& accounts, uint32_t n, Fr* tree, MerkleVariant variant);

// ---- building blocks, standard form in and out (tests) -----------------------------------------
void poseidon2_permutation_cpu(const Fr in[2], Fr out[2]);
Fr poseidon2_compress_cpu(const Fr& left, const Fr& right);  // Permutation([l, r])[1] + r
// pack = collateral | size_abs << 64 | entry_price << 128 | id << 192 | is_short << 208
Fr leaf_pack_cpu(uint64_t id, uint64_t collateral, uint64_t size_abs, uint64_t entry_price, uint8_t is_short);

// ---- witness.bin (member 2's format: gnark v0.14 binary witness, BN254) ------------------------
// File = 12-byte header + body. Header: uint32 big-endian nbPublic (3), nbSecret (5n), nbElements (3 + 5n).
// Body: (3 + 5n) elements of 32 bytes, big-endian, standard form:
//   Root, Price, BlockNumber, then for each account i: ID, Collateral, SizeAbs, IsShort, EntryPrice.

enum class WitnessVariant {
  Scalar,  // one thread, no OpenMP
  Omp,     // OpenMP: accounts split statically across threads, unhealthy count reduced
};
const char* witness_variant_name(WitnessVariant v);  // "scalar", "omp" (CSV names)

constexpr size_t kWitnessHeaderBytes = 12;
inline size_t witness_body_bytes_cpu(size_t n) { return (3 + 5 * n) * 32; }
void witness_header_cpu(size_t n, uint8_t out[kWitnessHeaderBytes]);

// Writes the whole body for accounts 0 .. n-1 (n >= 1; accounts as given, no padding, values not checked).
// root_be: 32 big-endian bytes (member 1's root), or nullptr for zeros. body: witness_body_bytes_cpu(n)
// bytes, every byte is written. Returns the number of accounts with margin < 0, or -1 for bad arguments.
long long build_witness_cpu(const AccountsView& accounts, size_t n, uint64_t price, uint64_t block_number,
                            const uint8_t* root_be, uint8_t* body, WitnessVariant variant);

// margin_scaled = (collateral*10^6 + size*(price - entry_price))*10000 - |size|*price*500 >= 0,
// size = -size_abs if is_short else size_abs (zk_interface.json notes).
bool is_healthy_cpu(uint64_t collateral, uint64_t size_abs, uint8_t is_short, uint64_t entry_price, uint64_t price);

// Root (standard form, as in the tree) -> 32 big-endian bytes, the format witness.bin and gen_witness take.
void fr_to_be32(const Fr& x, uint8_t out[32]);

}  // namespace zkla::cpu
