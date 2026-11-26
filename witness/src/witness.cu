// GPU witness generation kernels.
//
// Design (v1, intentionally simple):
//   * Inputs are SoA (one array per field) so neighbouring threads read neighbouring words.
//   * Output is written as 16-byte words (uint4). Each account occupies 5 elements x 32 B = 10 uint4,
//     and thread j writes uint4 j of the body, so a warp stores 512 contiguous bytes (fully coalesced).
//     A naive "one thread per account" writer would make each thread store 160 B with a 160 B stride.
//   * All values are < 2^64, so in a 32-byte big-endian element only the last 8 bytes are non-zero.
//   * Health check is a separate kernel: per-thread margin in 256-bit arithmetic, warp ballot,
//     one atomicAdd per warp.
#include "margin.cuh"
#include "witness.h"

#include <cstdio>
#include <cstring>
#include <fstream>
#include <stdexcept>

#define CUDA_CHECK(x)                                                                                                  \
  do {                                                                                                                 \
    cudaError_t err_ = (x);                                                                                            \
    if (err_ != cudaSuccess)                                                                                           \
      throw std::runtime_error(std::string("CUDA error: ") + cudaGetErrorString(err_) + " at " + __FILE__ + ":" +      \
                               std::to_string(__LINE__));                                                              \
  } while (0)

namespace zkla {
namespace {

constexpr int kU4PerElem = kElemBytes / 16;                    // 2
constexpr int kU4PerAccount = kElemsPerAccount * kU4PerElem;   // 10
constexpr int kPublicU4 = kNbPublic * kU4PerElem;              // 6
constexpr int kThreads = 256;

struct Root32 {
  uint8_t b[32];
};

__host__ __device__ __forceinline__ uint32_t bswap32(uint32_t x)
{
  return (x >> 24) | ((x >> 8) & 0xff00u) | ((x << 8) & 0xff0000u) | (x << 24);
}

// Second half (bytes 16..31) of a 32-byte big-endian element holding a 64-bit value.
__host__ __device__ __forceinline__ uint4 low_half_be(uint64_t v)
{
  return make_uint4(0u, 0u, bswap32(uint32_t(v >> 32)), bswap32(uint32_t(v)));
}

__device__ __forceinline__ void write_public(uint4* body, int t, uint64_t price, uint64_t block_number, const Root32& root);

__global__ void write_witness_kernel(
  AccountsDev acc, uint64_t price, uint64_t block_number, Root32 root, uint4* __restrict__ body)
{
  const size_t total = size_t(acc.n) * kU4PerAccount;
  const size_t stride = size_t(gridDim.x) * blockDim.x;
  const size_t tid = size_t(blockIdx.x) * blockDim.x + threadIdx.x;

  if (tid < kPublicU4) write_public(body, int(tid), price, block_number, root);

  uint4* acc_body = body + kPublicU4;
  for (size_t j = tid; j < total; j += stride) {
    const size_t a = j / kU4PerAccount;
    const int w = int(j - a * kU4PerAccount);
    if ((w & 1) == 0) {
      acc_body[j] = make_uint4(0u, 0u, 0u, 0u);
      continue;
    }
    uint64_t v;
    switch (w >> 1) { // circuit field order: ID, Collateral, SizeAbs, IsShort, EntryPrice
    case 0: v = acc.id[a]; break;
    case 1: v = acc.collateral[a]; break;
    case 2: v = acc.size_abs[a]; break;
    case 3: v = acc.is_short[a]; break;
    default: v = acc.entry_price[a]; break;
    }
    acc_body[j] = low_half_be(v);
  }
}

__global__ void health_kernel(AccountsDev acc, uint64_t price, int* __restrict__ unhealthy)
{
  const int stride = gridDim.x * blockDim.x;
  int local = 0;
  for (int i = blockIdx.x * blockDim.x + threadIdx.x; i < acc.n; i += stride)
    local += !is_healthy(acc.collateral[i], acc.size_abs[i], acc.is_short[i], acc.entry_price[i], price);
  // warp reduce then one atomic per warp
  for (int off = 16; off > 0; off >>= 1)
    local += __shfl_down_sync(0xffffffffu, local, off);
  if ((threadIdx.x & 31) == 0 && local) atomicAdd(unhealthy, local);
}

__device__ __forceinline__ void write_public(uint4* body, int t, uint64_t price, uint64_t block_number, const Root32& root)
{
  uint4 out;
  if (t < 2) {
    uint32_t w[4];
    for (int k = 0; k < 4; ++k) {
      const uint8_t* p = root.b + 16 * t + 4 * k;
      w[k] = uint32_t(p[0]) | uint32_t(p[1]) << 8 | uint32_t(p[2]) << 16 | uint32_t(p[3]) << 24;
    }
    out = make_uint4(w[0], w[1], w[2], w[3]);
  } else if (t & 1) {
    out = low_half_be(t == 3 ? price : block_number);
  } else {
    out = make_uint4(0u, 0u, 0u, 0u);
  }
  body[t] = out;
}

__device__ __forceinline__ void warp_count_add(bool bad, int* unhealthy)
{
  const unsigned m = __ballot_sync(0xffffffffu, bad);
  if ((threadIdx.x & 31) == 0 && m) atomicAdd(unhealthy, __popc(m));
}

// Naive: one thread per account; 10 strided uint4 stores per thread.
__global__ void naive_kernel(
  AccountsDev acc, uint64_t price, uint64_t block_number, Root32 root, uint4* __restrict__ body, int* unhealthy)
{
  const int a = blockIdx.x * blockDim.x + threadIdx.x;
  if (blockIdx.x == 0 && threadIdx.x < kPublicU4) write_public(body, threadIdx.x, price, block_number, root);
  bool bad = false;
  if (a < acc.n) {
    const uint64_t v[5] = {acc.id[a], acc.collateral[a], acc.size_abs[a], acc.is_short[a], acc.entry_price[a]};
    uint4* out = body + kPublicU4 + size_t(a) * kU4PerAccount;
#pragma unroll
    for (int k = 0; k < kElemsPerAccount; ++k) {
      out[2 * k] = make_uint4(0u, 0u, 0u, 0u);
      out[2 * k + 1] = low_half_be(v[k]);
    }
    bad = !is_healthy(v[1], v[2], uint8_t(v[3]), v[4], price);
  }
  if (unhealthy) warp_count_add(bad, unhealthy);
}

// Staged: SoA -> AoS transpose through shared memory, health check fused.
constexpr int kStagedAcc = 128; // accounts per block (blockDim must be >= kStagedAcc)

__global__ void staged_kernel(
  AccountsDev acc, uint64_t price, uint64_t block_number, Root32 root, uint4* __restrict__ body, int* unhealthy)
{
  __shared__ uint64_t vals[kStagedAcc * kElemsPerAccount];
  const int base = blockIdx.x * kStagedAcc;
  const int cnt = min(kStagedAcc, acc.n - base);
  const int t = threadIdx.x;

  if (blockIdx.x == 0 && t < kPublicU4) write_public(body, t, price, block_number, root);

  // Phase 1: coalesced SoA loads + health check.
  bool bad = false;
  if (t < cnt) {
    const int a = base + t;
    const uint64_t coll = acc.collateral[a], size = acc.size_abs[a], entry = acc.entry_price[a];
    const uint8_t sh = acc.is_short[a];
    vals[t * 5 + 0] = acc.id[a];
    vals[t * 5 + 1] = coll;
    vals[t * 5 + 2] = size;
    vals[t * 5 + 3] = sh;
    vals[t * 5 + 4] = entry;
    bad = !is_healthy(coll, size, sh, entry, price);
  }
  if (unhealthy && t < kStagedAcc) warp_count_add(bad, unhealthy); // warps 0..3 only (whole warps)
  __syncthreads();

  // Phase 2: coalesced uint4 stores of this block's contiguous output range.
  uint4* out = body + kPublicU4 + size_t(base) * kU4PerAccount;
  const int words = cnt * kU4PerAccount;
  for (int w = t; w < words; w += blockDim.x) {
    const int a = w / kU4PerAccount;
    const int r = w - a * kU4PerAccount;
    out[w] = (r & 1) ? low_half_be(vals[a * 5 + (r >> 1)]) : make_uint4(0u, 0u, 0u, 0u);
  }
}

int grid_for(size_t work)
{
  int dev = 0, sms = 0;
  cudaGetDevice(&dev);
  cudaDeviceGetAttribute(&sms, cudaDevAttrMultiProcessorCount, dev);
  size_t blocks = (work + kThreads - 1) / kThreads;
  size_t cap = size_t(sms > 0 ? sms : 80) * 8;
  if (blocks > cap) blocks = cap;
  return int(blocks < 1 ? 1 : blocks);
}

} // namespace

DeviceAccounts::DeviceAccounts(const AccountsHost& h, cudaStream_t stream)
{
  const size_t n = size_t(h.n);
  const size_t u64_bytes = n * sizeof(uint64_t);
  CUDA_CHECK(cudaMalloc(&buf_, 4 * u64_bytes + n));
  auto* base = static_cast<uint8_t*>(buf_);
  auto* id = reinterpret_cast<uint64_t*>(base);
  auto* coll = reinterpret_cast<uint64_t*>(base + u64_bytes);
  auto* size = reinterpret_cast<uint64_t*>(base + 2 * u64_bytes);
  auto* entry = reinterpret_cast<uint64_t*>(base + 3 * u64_bytes);
  auto* sh = base + 4 * u64_bytes;
  CUDA_CHECK(cudaMemcpyAsync(id, h.id.data(), u64_bytes, cudaMemcpyHostToDevice, stream));
  CUDA_CHECK(cudaMemcpyAsync(coll, h.collateral.data(), u64_bytes, cudaMemcpyHostToDevice, stream));
  CUDA_CHECK(cudaMemcpyAsync(size, h.size_abs.data(), u64_bytes, cudaMemcpyHostToDevice, stream));
  CUDA_CHECK(cudaMemcpyAsync(entry, h.entry_price.data(), u64_bytes, cudaMemcpyHostToDevice, stream));
  CUDA_CHECK(cudaMemcpyAsync(sh, h.is_short.data(), n, cudaMemcpyHostToDevice, stream));
  v_ = AccountsDev{h.n, id, coll, size, entry, sh};
}

DeviceAccounts::~DeviceAccounts() { cudaFree(buf_); }

void gen_witness(
  const AccountsDev& acc,
  uint64_t price,
  uint64_t block_number,
  const uint8_t* root_be,
  uint8_t* d_body,
  int* d_unhealthy,
  cudaStream_t stream,
  Kernel kernel)
{
  if (reinterpret_cast<uintptr_t>(d_body) % 16 != 0) throw std::runtime_error("gen_witness: d_body must be 16-byte aligned");
  Root32 root{};
  if (root_be) std::memcpy(root.b, root_be, 32);
  uint4* body = reinterpret_cast<uint4*>(d_body);
  if (d_unhealthy) CUDA_CHECK(cudaMemsetAsync(d_unhealthy, 0, sizeof(int), stream));

  switch (kernel) {
  case Kernel::Naive:
    naive_kernel<<<(acc.n + kThreads - 1) / kThreads, kThreads, 0, stream>>>(
      acc, price, block_number, root, body, d_unhealthy);
    break;
  case Kernel::Coalesced:
    write_witness_kernel<<<grid_for(size_t(acc.n) * kU4PerAccount), kThreads, 0, stream>>>(
      acc, price, block_number, root, body);
    if (d_unhealthy) {
      CUDA_CHECK(cudaGetLastError());
      health_kernel<<<grid_for(size_t(acc.n)), kThreads, 0, stream>>>(acc, price, d_unhealthy);
    }
    break;
  case Kernel::Staged:
    staged_kernel<<<(acc.n + kStagedAcc - 1) / kStagedAcc, kThreads, 0, stream>>>(
      acc, price, block_number, root, body, d_unhealthy);
    break;
  }
  CUDA_CHECK(cudaGetLastError());
}

const char* kernel_name(Kernel k)
{
  switch (k) {
  case Kernel::Naive: return "naive";
  case Kernel::Coalesced: return "coalesced";
  default: return "staged";
  }
}

int gen_witness_file(const AccountsHost& h, const uint8_t* root_be, const std::string& out_path, Kernel kernel)
{
  cudaStream_t s;
  CUDA_CHECK(cudaStreamCreate(&s));
  const size_t bytes = witness_body_bytes(h.n);
  uint8_t* d_body = nullptr;
  int* d_unhealthy = nullptr;
  CUDA_CHECK(cudaMalloc(&d_body, bytes));
  CUDA_CHECK(cudaMalloc(&d_unhealthy, sizeof(int)));

  std::vector<uint8_t> file(kHeaderBytes + bytes);
  int unhealthy = 0;
  {
    DeviceAccounts dacc(h, s);
    gen_witness(dacc.view(), h.price, h.block_number, root_be, d_body, d_unhealthy, s, kernel);
    CUDA_CHECK(cudaMemcpyAsync(file.data() + kHeaderBytes, d_body, bytes, cudaMemcpyDeviceToHost, s));
    CUDA_CHECK(cudaMemcpyAsync(&unhealthy, d_unhealthy, sizeof(int), cudaMemcpyDeviceToHost, s));
    CUDA_CHECK(cudaStreamSynchronize(s));
  }
  cudaFree(d_body);
  cudaFree(d_unhealthy);
  cudaStreamDestroy(s);

  witness_header(h.n, file.data());
  std::ofstream f(out_path, std::ios::binary);
  if (!f) throw std::runtime_error("cannot write " + out_path);
  f.write(reinterpret_cast<const char*>(file.data()), std::streamsize(file.size()));
  return unhealthy;
}

int gen_witness_cpu(const AccountsHost& h, const uint8_t* root_be, std::vector<uint8_t>& body)
{
  body.assign(witness_body_bytes(h.n), 0);
  auto put = [&](size_t elem, uint64_t v) {
    uint8_t* p = body.data() + elem * kElemBytes + 24;
    for (int b = 0; b < 8; ++b)
      p[b] = uint8_t(v >> (56 - 8 * b));
  };
  if (root_be) std::memcpy(body.data(), root_be, 32);
  put(1, h.price);
  put(2, h.block_number);
  int unhealthy = 0;
  for (int i = 0; i < h.n; ++i) {
    const size_t e = kNbPublic + size_t(i) * kElemsPerAccount;
    put(e + 0, h.id[i]);
    put(e + 1, h.collateral[i]);
    put(e + 2, h.size_abs[i]);
    put(e + 3, h.is_short[i]);
    put(e + 4, h.entry_price[i]);
    unhealthy += !is_healthy(h.collateral[i], h.size_abs[i], h.is_short[i], h.entry_price[i], h.price);
  }
  return unhealthy;
}

} // namespace zkla
