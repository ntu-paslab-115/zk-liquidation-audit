// Optimized GPU Merkle tree: each block builds a whole subtree in shared memory.
//
//   pass 1 (leaves):  block b takes leaves [b*m, (b+1)*m): every thread hashes one leaf
//                     (pack + Compress(pack, 0)), then the block builds the log2(m) levels above in
//                     shared memory, synchronizing with __syncthreads() between levels.
//                     Output: n/m subtree roots (plus every node, written to d_tree on the way).
//   pass 2, 3, ...:   the same kernel, but reading the previous pass's top level from d_tree instead
//                     of hashing accounts, until one node (the root) is left.
//   With tile m = 256 and n = 2^16: pass 1 -> 256 subtree roots, pass 2 -> root. 2 launches instead
//   of the naive version's 17.
//
// Why this is faster than merkle_naive.cu:
//   - Fewer launches: a level boundary inside a block is a __syncthreads() (~tens of ns), not a kernel
//     launch + global synchronization (~a few us each, on the critical path of every level).
//   - Fewer global memory round trips: children are read from shared memory, not re-loaded from
//     d_tree by the next kernel, and they stay in Montgomery form (no conversion per level).
//     Every node is still written to d_tree once (standard form) because the API returns the tree.
//   - Leaf hashing is fused into the first pass (no separate leaf kernel).
//   The cost: inside a block, upper levels leave threads idle (m/2, m/4, ... active), the same thing
//   the naive version suffers from, but only for the few hashes of the top of each subtree.
//
// Warp divergence (`compact` switch, for the ablation):
//   compact = true:  at a level with w/2 parents, threads 0 .. w/2-1 do the work ("if (t < w/2)").
//                    The active threads are contiguous, so whole warps go idle together and every
//                    warp that still works has all 32 threads active (except the last < 32 hashes).
//   compact = false: classic in-place strided reduction: thread t works if t is a multiple of the
//                    stride (2, 4, 8, ...). Active threads are spread over all warps, so every warp
//                    stays busy for one useful lane out of 2, 4, 8, ... (divergence). Kept only as the
//                    "before" of this optimization.
//
// Tile size: runtime, a power of two, 2 <= tile <= kMaxTile (a tile of 1 would climb 0 levels per
// pass); a pass with fewer nodes left than the tile runs one block of all of them (m = width).
// kMaxTile = 512 because a hash thread needs ~80 registers (ptxas -v, sm_89) and an SM has 64K
// registers: a block of 1024 threads would not fit.
//
// Register cap (ZKLA_FUSED_MIN_BLOCKS, CMake option MERKLE_FUSED_MIN_BLOCKS, default 2):
//   __launch_bounds__(512, 2) asks the compiler for >= 2 blocks of 512 threads per SM, i.e. <= 64
//   registers per thread (32 bytes spill). Why: a block keeps its SM slot while it climbs its subtree,
//   so if all n leaf threads do not fit on the GPU at once, the blocks that do not fit wait for a whole
//   subtree. At 80 registers an SM holds 768 threads (RTX 4080 SUPER: 80 SMs -> 61440 < 2^16); at 64
//   registers it holds 1024 (81920 >= 2^16). Measured on the 4080 SUPER, n = 2^16: 3.70 -> 3.16 ms,
//   other n unchanged. Set to 1 to switch it off (ablation).
#include "merkle_internal.h"
#include "pack.cuh"
#include "poseidon2.cuh"

#ifndef ZKLA_FUSED_MIN_BLOCKS
#define ZKLA_FUSED_MIN_BLOCKS 2
#endif

namespace {

__device__ inline fr_t load_mont(const Fr& x) { return fr_to_mont(fr_from_u64x4(x.limb)); }
__device__ inline void store_std(Fr& dst, const fr_t& x_mont) { fr_to_u64x4(fr_from_mont(x_mont), dst.limb); }

// Start of level l in the flattened tree (leaves = level 0): n + n/2 + ... (l terms) = 2(n - n/2^l).
__host__ __device__ inline size_t level_offset(uint32_t n, uint32_t l) { return 2 * ((size_t)n - (n >> l)); }

// One subtree per block. Input: level `base` of the tree (n >> base nodes), either hashed here from
// the accounts (kFromAccounts, base = 0) or read from d_tree. blockDim.x = m nodes of level `base` per
// block; builds levels base+1 .. base+log2(m) and writes them to d_tree.
template <bool kFromAccounts, bool kCompact>
__global__ void __launch_bounds__(kMaxTile, ZKLA_FUSED_MIN_BLOCKS)
    k_subtree(LeafSource src, uint32_t n, uint32_t base, Fr* __restrict__ tree) {
  // Dynamic shared memory (m nodes, Montgomery form); declared as raw words, viewed as fr_t.
  extern __shared__ uint4 smem_raw[];
  fr_t* sh = reinterpret_cast<fr_t*>(smem_raw);

  const uint32_t t = threadIdx.x, m = blockDim.x;
  const uint32_t g = blockIdx.x * m + t;  // this thread's node index within level `base`

  fr_t x;
  if (kFromAccounts) {
    const fr_t pack = src.aos ? account_pack(src.aos[g]) : account_pack_soa(src.soa, g);
    x = poseidon2_compress(fr_to_mont(pack), fr_zero());  // 0 is 0 in Montgomery form
    store_std(tree[g], x);
  } else {
    x = load_mont(tree[level_offset(n, base) + g]);
  }
  sh[t] = x;

  uint32_t level = base;
  if (kCompact) {
    // Level with w nodes in sh[0 .. w-1] -> w/2 parents in sh[0 .. w/2-1].
    for (uint32_t w = m; w > 1; w /= 2) {
      __syncthreads();  // children of this level are all in sh
      level++;
      const bool active = t < w / 2;
      fr_t p;
      if (active) p = poseidon2_compress(sh[2 * t], sh[2 * t + 1]);
      __syncthreads();  // everyone has read its children before any parent overwrites sh[t]
      if (active) {
        sh[t] = p;
        store_std(tree[level_offset(n, level) + blockIdx.x * (w / 2) + t], p);
      }
    }
  } else {
    // Strided: the node at position j*stride/2 of sh is node j of the current level. A thread reads
    // sh[t] and sh[t + half]; neither is written by another thread in the same step, so one barrier
    // per level is enough.
    for (uint32_t stride = 2; stride <= m; stride *= 2) {
      __syncthreads();
      level++;
      const uint32_t half = stride / 2;
      if (t % stride == 0) {
        fr_t p = poseidon2_compress(sh[t], sh[t + half]);
        sh[t] = p;
        store_std(tree[level_offset(n, level) + blockIdx.x * (m / stride) + t / stride], p);
      }
    }
  }
}

template <bool kCompact>
cudaError_t launch_pass(bool from_accounts, const LeafSource& src, uint32_t n, uint32_t base, uint32_t m, Fr* tree,
                        cudaStream_t s) {
  const uint32_t width = n >> base;
  const size_t smem = sizeof(fr_t) * m;
  if (from_accounts)
    k_subtree<true, kCompact><<<width / m, m, smem, s>>>(src, n, base, tree);
  else
    k_subtree<false, kCompact><<<width / m, m, smem, s>>>(src, n, base, tree);
  return cudaGetLastError();
}

inline uint32_t log2u(uint32_t x) {
  uint32_t l = 0;
  while (x > 1) x >>= 1, l++;
  return l;
}

}  // namespace

cudaError_t merkle_fused_launch(const LeafSource& leaves, uint32_t n, Fr* d_tree, cudaStream_t stream,
                                uint32_t tile, bool compact) {
  if (tile < 2 || tile > kMaxTile || (tile & (tile - 1))) return cudaErrorInvalidValue;
  uint32_t base = 0;  // level the next pass starts from
  for (bool first = true; first || (n >> base) > 1; first = false) {
    // A pass needs a full tile per block; when fewer nodes are left, one block takes all of them.
    const uint32_t width = n >> base;
    const uint32_t m = width < tile ? width : tile;
    cudaError_t e = compact ? launch_pass<true>(first, leaves, n, base, m, d_tree, stream)
                            : launch_pass<false>(first, leaves, n, base, m, d_tree, stream);
    if (e != cudaSuccess) return e;
    base += log2u(m);
  }
  return cudaSuccess;
}
