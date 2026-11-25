// Internal declarations shared by the tree builders, merkle_api.cu and the tests (not public API).
#pragma once
#include <cuda_runtime.h>

#include "merkle.h"

// Tree layout used by every builder (spec of build_merkle's d_tree):
//   level 0 (leaves) at [0, n), level 1 at [n, n + n/2), ..., root at index 2n - 2.
// All nodes in standard form (hand-off format).

// Basic version: 1 leaf kernel + 1 kernel per internal level (log2(n) + 1 launches), all enqueued
// on `stream`, no synchronization. d_accounts: exactly n accounts (padded), n a power of two.
// Returns the launch error, if any.
cudaError_t merkle_naive_launch(const Account* d_accounts, uint32_t n, Fr* d_tree, cudaStream_t stream);
