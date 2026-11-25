// Internal declarations shared by the tree builders, merkle_api.cu, the tests and the benchmark
// (not public API: member 4 only uses build_merkle in include/merkle.h).
#pragma once
#include <cuda_runtime.h>

#include "merkle.h"

// Tree layout used by every builder (spec of build_merkle's d_tree):
//   level 0 (leaves) at [0, n), level 1 at [n, n + n/2), ..., root at index 2n - 2.
// All nodes in standard form (hand-off format).
// Every launch function only enqueues on `stream` (no synchronization) and returns the launch error.
// Inputs: d_accounts = exactly n accounts (padded), n a power of two, 1 <= n <= MERKLE_MAX_N.

// ---- naive (src/merkle_naive.cu) ----------------------------------------------------------------
// 1 leaf kernel + 1 kernel per internal level: log2(n) + 1 launches.
cudaError_t merkle_naive_launch(const Account* d_accounts, uint32_t n, Fr* d_tree, cudaStream_t stream);

// Naive + CUDA Graph (comparison version): the same log2(n) + 1 kernels recorded once into a graph and
// submitted with one cudaGraphLaunch. Separates "fewer launch calls" from "shared memory fusion".
// The graph is bound to these pointers and this n; create once, launch many times, then destroy.
cudaError_t merkle_naive_graph_create(const Account* d_accounts, uint32_t n, Fr* d_tree, cudaGraphExec_t* out);

// ---- fused (src/merkle_fused.cu) ----------------------------------------------------------------
// Each block builds a subtree of `tile` nodes in shared memory; ceil(log2(n) / log2(tile)) launches.
// tile: power of two, 2 <= tile <= kMaxTile. compact = false selects the divergent strided version.
constexpr uint32_t kMaxTile = 512;
cudaError_t merkle_fused_launch(const Account* d_accounts, uint32_t n, Fr* d_tree, cudaStream_t stream,
                                uint32_t tile, bool compact);

// ---- selection (src/merkle_api.cu) --------------------------------------------------------------
// Every optimization can be switched off for the ablation (bench_merkle, member 6).
enum MerkleVariant { MERKLE_NAIVE = 0, MERKLE_FUSED = 1 };
struct MerkleOptions {
  MerkleVariant variant = MERKLE_FUSED;
  uint32_t tile = 256;  // fused only
  bool compact = true;  // fused only
};

// build_merkle with explicit options (argument checks as build_merkle). build_merkle = default options.
int build_merkle_with(const Account* d_accounts, uint32_t n, Fr* d_tree, cudaStream_t stream,
                      const MerkleOptions& opt);
