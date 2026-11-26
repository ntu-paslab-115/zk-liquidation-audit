// Public entry points: build_merkle / build_merkle_soa (device in/out, async; AoS / SoA accounts) and
// build_merkle_host (host in/out, sync).
// Declared in include/merkle.h. Must not depend on ICICLE.
#include <cstring>

#include "merkle.h"
#include "merkle_internal.h"

namespace {

bool valid_n(uint32_t n) { return n >= 1 && n <= MERKLE_MAX_N && (n & (n - 1)) == 0; }

// Frees device memory on every return path of build_merkle_host.
struct DeviceBuffer {
  void* p = nullptr;
  ~DeviceBuffer() {
    if (p) cudaFree(p);
  }
};

}  // namespace

int build_merkle_with(const LeafSource& leaves, uint32_t n, Fr* d_tree, cudaStream_t stream,
                      const MerkleOptions& opt) {
  const MerkleAccountsSoA& s = leaves.soa;
  const bool have_accounts =
      leaves.aos || (s.id && s.collateral && s.size_abs && s.entry_price && s.is_short);
  if (!have_accounts || !d_tree || !valid_n(n)) return MERKLE_ERR_INVALID;
  cudaError_t e;
  switch (opt.variant) {
    case MERKLE_NAIVE:
      e = merkle_naive_launch(leaves, n, d_tree, stream);
      break;
    case MERKLE_FUSED:
      if (opt.tile < 2 || opt.tile > kMaxTile || (opt.tile & (opt.tile - 1))) return MERKLE_ERR_INVALID;
      e = merkle_fused_launch(leaves, n, d_tree, stream, opt.tile, opt.compact);
      break;
    default:
      return MERKLE_ERR_INVALID;
  }
  return e == cudaSuccess ? MERKLE_OK : MERKLE_ERR_CUDA;
}

// Default: fused, tile 256, compact (see MerkleOptions; chosen from bench_merkle results).
extern "C" int build_merkle(const Account* d_accounts, uint32_t n, Fr* d_tree, cudaStream_t stream) {
  if (!d_accounts) return MERKLE_ERR_INVALID;
  return build_merkle_with(leaves_aos(d_accounts), n, d_tree, stream, MerkleOptions{});
}

// SoA input (member 2's layout), for the pipeline: the tree is built from the same device copy of the
// accounts the witness kernel reads, so the accounts are loaded and copied to the GPU once.
extern "C" int build_merkle_soa(const MerkleAccountsSoA* d_accounts, uint32_t n, Fr* d_tree, cudaStream_t stream) {
  if (!d_accounts) return MERKLE_ERR_INVALID;
  return build_merkle_with(leaves_soa(*d_accounts), n, d_tree, stream, MerkleOptions{});
}

extern "C" int build_merkle_host(const Account* h_accounts, uint32_t n, Fr* h_root, Fr* h_tree) {
  if (!h_accounts || !h_root || !valid_n(n)) return MERKLE_ERR_INVALID;
  // Cheap on the host, and catches unpadded or wrongly ordered input before it silently changes the root.
  for (uint32_t i = 0; i < n; i++)
    if (h_accounts[i].id != i || h_accounts[i].is_short > 1) return MERKLE_ERR_INVALID;

  const size_t nodes = 2 * (size_t)n - 1;
  DeviceBuffer d_acc, d_tree;
  if (cudaMalloc(&d_acc.p, sizeof(Account) * n) != cudaSuccess) return MERKLE_ERR_CUDA;
  if (cudaMalloc(&d_tree.p, sizeof(Fr) * nodes) != cudaSuccess) return MERKLE_ERR_CUDA;
  if (cudaMemcpy(d_acc.p, h_accounts, sizeof(Account) * n, cudaMemcpyHostToDevice) != cudaSuccess)
    return MERKLE_ERR_CUDA;

  int rc = build_merkle((const Account*)d_acc.p, n, (Fr*)d_tree.p, 0);
  if (rc != MERKLE_OK) return rc;
  if (cudaDeviceSynchronize() != cudaSuccess) return MERKLE_ERR_CUDA;  // execution errors show up here

  Fr* d_nodes = (Fr*)d_tree.p;
  if (cudaMemcpy(h_root, d_nodes + (nodes - 1), sizeof(Fr), cudaMemcpyDeviceToHost) != cudaSuccess)
    return MERKLE_ERR_CUDA;
  if (h_tree && cudaMemcpy(h_tree, d_nodes, sizeof(Fr) * nodes, cudaMemcpyDeviceToHost) != cudaSuccess)
    return MERKLE_ERR_CUDA;
  return MERKLE_OK;
}
