// GPU witness generation for the liquidation-audit circuit (member 2).
//
// Mirrors the Go reference in 3_gpu-zk-liquidation-audit/zk-compat:
//   - accounts.json format and validation: zkc.Load
//   - margin formula / health check:        zkc.Margin
//   - witness element order:                audit.AuditCircuit
//
// witness.bin layout (gnark backend/witness binary format, BN254):
//   uint32 BE nbPublic  (= 3)
//   uint32 BE nbSecret  (= 5 * n)
//   uint32 BE nbElements (= 3 + 5 * n)
//   nbElements x 32-byte big-endian field elements (regular form, not Montgomery):
//     public : Root, Price, BlockNumber
//     secret : for i in 0..n-1: ID, Collateral, SizeAbs, IsShort, EntryPrice
#pragma once

#include <cstddef>
#include <cstdint>
#include <string>
#include <vector>

#include <cuda_runtime.h>

namespace zkla {

constexpr int kElemBytes = 32;
constexpr int kElemsPerAccount = 5;
constexpr int kNbPublic = 3;
constexpr int kHeaderBytes = 12;

// Host-side accounts in SoA layout, padded to n (power of two) with zero accounts (id = index).
struct AccountsHost {
  uint64_t block_number = 0;
  uint64_t price = 0;
  int n = 0;
  std::vector<uint64_t> id, collateral, size_abs, entry_price;
  std::vector<uint8_t> is_short; // 0 = long, 1 = short
};

// Device-side view (SoA). Pointers are device memory owned by the caller.
struct AccountsDev {
  int n = 0;
  const uint64_t* id = nullptr;
  const uint64_t* collateral = nullptr;
  const uint64_t* size_abs = nullptr;
  const uint64_t* entry_price = nullptr;
  const uint8_t* is_short = nullptr;
};

// Parse and validate accounts.json (same rules as zkc.Load). Throws std::runtime_error.
AccountsHost load_accounts(const std::string& path);

// Number of bytes of the element body (public + secret elements, no header).
inline size_t witness_body_bytes(int n) { return size_t(kNbPublic + kElemsPerAccount * n) * kElemBytes; }

// RAII owner of device copies of the accounts.
class DeviceAccounts
{
public:
  explicit DeviceAccounts(const AccountsHost& h, cudaStream_t stream = 0);
  ~DeviceAccounts();
  DeviceAccounts(const DeviceAccounts&) = delete;
  DeviceAccounts& operator=(const DeviceAccounts&) = delete;
  const AccountsDev& view() const { return v_; }

private:
  AccountsDev v_;
  void* buf_ = nullptr;
};

// Kernel variants (for the ablation study).
//   Naive     : one thread per account, each thread stores its 160 B (strided, uncoalesced); health fused.
//   Coalesced : v1. thread j stores 16-byte word j (coalesced); health in a second kernel.
//   Staged    : v2 (default). Block loads 128 accounts (SoA, coalesced), computes health,
//               stages the 5 values in shared memory, then all threads store coalesced uint4 words.
//               One kernel, inputs read once.
enum class Kernel { Naive, Coalesced, Staged };
const char* kernel_name(Kernel k);

// Core module call for member 4's pipeline.
//   d_body        : device buffer of witness_body_bytes(n) bytes (16-byte aligned, e.g. from cudaMalloc)
//   root_be       : 32-byte big-endian Merkle root from member 1 (nullptr -> zeros, fill later)
//   d_unhealthy   : device int, receives number of accounts with margin < 0 (nullptr -> skipped)
// Everything is enqueued on `stream`; no host synchronization.
void gen_witness(
  const AccountsDev& acc,
  uint64_t price,
  uint64_t block_number,
  const uint8_t* root_be,
  uint8_t* d_body,
  int* d_unhealthy,
  cudaStream_t stream,
  Kernel kernel = Kernel::Staged);

// Convenience: gen_witness + copy back + write a gnark-compatible witness.bin.
// Returns the number of unhealthy accounts.
int gen_witness_file(
  const AccountsHost& h, const uint8_t* root_be, const std::string& out_path, Kernel kernel = Kernel::Staged);

// CPU reference (single thread) producing the same body bytes and unhealthy count.
int gen_witness_cpu(const AccountsHost& h, const uint8_t* root_be, std::vector<uint8_t>& body);

// 12-byte gnark witness header for n accounts.
void witness_header(int n, uint8_t out[kHeaderBytes]);

// Parse a 64-char hex string into 32 big-endian bytes. Throws on bad input.
void parse_hex32(const std::string& hex, uint8_t out[32]);

} // namespace zkla
