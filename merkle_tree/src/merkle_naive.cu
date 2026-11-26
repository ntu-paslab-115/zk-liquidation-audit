// Basic GPU Merkle tree: one thread per hash, one kernel launch per tree level.
//
//   leaf kernel:  thread i  -> tree[i] = Compress(pack(account[i]), 0)            (n threads)
//   level kernel: thread i  -> parent[i] = Compress(child[2i], child[2i+1])       (n/2, n/4, ..., 1)
//
// Parallelization:
//   - All hashes inside one level are independent, so a level is a single data-parallel kernel.
//   - Level l+1 needs all of level l. The kernel boundary is the global synchronization: kernels
//     on the same stream run in order, and every write of one kernel is visible to the next.
//   - Cost of this simplicity: log2(n) + 1 launches, and the upper levels have very few threads
//     (the last kernels run 4, 2, 1 threads on a GPU with >100 SMs), so launch overhead and idle
//     SMs dominate there. merkle_fused.cu (phase 2) attacks exactly this.
//
// Memory: accounts and nodes are 32 bytes and consecutive threads read consecutive elements, so a
// warp's loads coalesce. Nodes are stored in standard form (the hand-off format); each thread
// converts to Montgomery form for hashing and back, ~3 extra multiplications per ~186 in a hash.
#include "merkle_internal.h"
#include "pack.cuh"
#include "poseidon2.cuh"

namespace {

constexpr int kBlock = 256;

__device__ inline fr_t load_mont(const Fr& x) { return fr_to_mont(fr_from_u64x4(x.limb)); }
__device__ inline void store_std(Fr& dst, const fr_t& x_mont) { fr_to_u64x4(fr_from_mont(x_mont), dst.limb); }

// tree[i] = Compress(pack(account[i]), 0) for i < n
__global__ void k_leaves(LeafSource src, uint32_t n, Fr* __restrict__ leaves) {
  uint32_t i = blockIdx.x * blockDim.x + threadIdx.x;
  if (i >= n) return;
  fr_t pack = fr_to_mont(src.aos ? account_pack(src.aos[i]) : account_pack_soa(src.soa, i));
  store_std(leaves[i], poseidon2_compress(pack, fr_zero()));  // 0 is 0 in Montgomery form too
}

// parent[i] = Compress(child[2i], child[2i+1]) for i < n_parents
__global__ void k_level(const Fr* __restrict__ child, uint32_t n_parents, Fr* __restrict__ parent) {
  uint32_t i = blockIdx.x * blockDim.x + threadIdx.x;
  if (i >= n_parents) return;
  store_std(parent[i], poseidon2_compress(load_mont(child[2 * i]), load_mont(child[2 * i + 1])));
}

inline uint32_t blocks_for(uint32_t threads) { return (threads + kBlock - 1) / kBlock; }

}  // namespace

cudaError_t merkle_naive_launch(const LeafSource& leaves, uint32_t n, Fr* d_tree, cudaStream_t stream) {
  k_leaves<<<blocks_for(n), kBlock, 0, stream>>>(leaves, n, d_tree);
  cudaError_t e = cudaGetLastError();
  if (e != cudaSuccess) return e;

  // Walk up: `child` is the start of the current level, `width` its node count.
  Fr* child = d_tree;
  for (uint32_t width = n; width > 1; width /= 2) {
    Fr* parent = child + width;
    k_level<<<blocks_for(width / 2), kBlock, 0, stream>>>(child, width / 2, parent);
    if ((e = cudaGetLastError()) != cudaSuccess) return e;
    child = parent;
  }
  return cudaSuccess;
}

// Record the naive launches into a CUDA Graph. Capture needs a non-default stream; the captured
// kernels are not executed during capture, only recorded.
cudaError_t merkle_naive_graph_create(const LeafSource& leaves, uint32_t n, Fr* d_tree, cudaGraphExec_t* out) {
  cudaStream_t s;
  cudaError_t e = cudaStreamCreateWithFlags(&s, cudaStreamNonBlocking);
  if (e != cudaSuccess) return e;
  cudaGraph_t g = nullptr;
  e = cudaStreamBeginCapture(s, cudaStreamCaptureModeThreadLocal);
  if (e == cudaSuccess) {
    cudaError_t launch = merkle_naive_launch(leaves, n, d_tree, s);
    e = cudaStreamEndCapture(s, &g);  // always end the capture, even if a launch failed
    if (e == cudaSuccess) e = launch;
  }
  if (e == cudaSuccess) e = cudaGraphInstantiate(out, g, 0);
  if (g) cudaGraphDestroy(g);  // the executable graph keeps its own copy
  cudaStreamDestroy(s);
  return e;
}
