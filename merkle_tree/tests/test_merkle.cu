// Test the hash (and later pack / every tree level) against interfaces/zk_interface.json.
//
// Currently:
//   1. Montgomery-form round keys in __constant__ == to_mont(standard-form keys from the json)
//   2. permutation_vectors: poseidon2_permute on CPU and GPU
//   3. compress_vectors:    poseidon2_compress on CPU and GPU
// Exit code 0 = all passed.
#include <cstdio>
#include <cstring>

#include "poseidon2.cuh"
#include "test_vectors.h"

#define CUDA_CHECK(x)                                                                    \
  do {                                                                                   \
    cudaError_t e_ = (x);                                                                \
    if (e_ != cudaSuccess) {                                                             \
      fprintf(stderr, "%s:%d: %s: %s\n", __FILE__, __LINE__, #x, cudaGetErrorString(e_)); \
      exit(1);                                                                           \
    }                                                                                    \
  } while (0)

static int g_fail = 0, g_checks = 0;

static void check(const char* what, int i, const uint64_t got[4], const uint64_t want[4]) {
  g_checks++;
  if (memcmp(got, want, 4 * sizeof(uint64_t)) == 0) return;
  g_fail++;
  fprintf(stderr, "FAIL %s [%d]\n  got  %016llx%016llx%016llx%016llx\n  want %016llx%016llx%016llx%016llx\n",
          what, i, (unsigned long long)got[3], (unsigned long long)got[2], (unsigned long long)got[1],
          (unsigned long long)got[0], (unsigned long long)want[3], (unsigned long long)want[2],
          (unsigned long long)want[1], (unsigned long long)want[0]);
}

// ---- hash wrappers in hand-off layout (standard form in, standard form out) --------------------
__host__ __device__ void permute_std(const uint64_t in0[4], const uint64_t in1[4], uint64_t out0[4], uint64_t out1[4]) {
  fr_t x0 = fr_to_mont(fr_from_u64x4(in0)), x1 = fr_to_mont(fr_from_u64x4(in1));
  poseidon2_permute(x0, x1);
  fr_to_u64x4(fr_from_mont(x0), out0);
  fr_to_u64x4(fr_from_mont(x1), out1);
}

__host__ __device__ void compress_std(const uint64_t l[4], const uint64_t r[4], uint64_t out[4]) {
  fr_t y = poseidon2_compress(fr_to_mont(fr_from_u64x4(l)), fr_to_mont(fr_from_u64x4(r)));
  fr_to_u64x4(fr_from_mont(y), out);
}

struct PermOut { uint64_t out0[4], out1[4]; };
struct HashOut { uint64_t out[4]; };

__global__ void k_permute(const PermVec* v, PermOut* o, int n) {
  int i = blockIdx.x * blockDim.x + threadIdx.x;
  if (i < n) permute_std(v[i].in0, v[i].in1, o[i].out0, o[i].out1);
}

__global__ void k_compress(const CompressVec* v, HashOut* o, int n) {
  int i = blockIdx.x * blockDim.x + threadIdx.x;
  if (i < n) compress_std(v[i].left, v[i].right, o[i].out);
}

// Copy `n` items to the GPU, run `kernel`, copy the results back.
template <typename In, typename Out, typename K>
static void run_on_gpu(K kernel, const In* in, Out* out, int n) {
  In* d_in;
  Out* d_out;
  CUDA_CHECK(cudaMalloc(&d_in, sizeof(In) * n));
  CUDA_CHECK(cudaMalloc(&d_out, sizeof(Out) * n));
  CUDA_CHECK(cudaMemcpy(d_in, in, sizeof(In) * n, cudaMemcpyHostToDevice));
  CUDA_CHECK(cudaMemset(d_out, 0, sizeof(Out) * n));
  kernel<<<(n + 127) / 128, 128>>>(d_in, d_out, n);
  CUDA_CHECK(cudaGetLastError());
  CUDA_CHECK(cudaMemcpy(out, d_out, sizeof(Out) * n, cudaMemcpyDeviceToHost));
  cudaFree(d_in);
  cudaFree(d_out);
}

static void test_round_keys() {
  // Device copy == host copy (both from the generated macros) ...
  fr_t d_full[POSEIDON2_FULL_ROUNDS][2], d_part[POSEIDON2_PARTIAL_ROUNDS];
  CUDA_CHECK(cudaMemcpyFromSymbol(d_full, POSEIDON2_D_RC_FULL, sizeof(d_full)));
  CUDA_CHECK(cudaMemcpyFromSymbol(d_part, POSEIDON2_D_RC_PARTIAL, sizeof(d_part)));
  uint64_t got[4], want[4];
  // ... and == to_mont(standard-form keys), computed with fr.cuh.
  for (int r = 0; r < POSEIDON2_FULL_ROUNDS; r++)
    for (int k = 0; k < 2; k++) {
      fr_to_u64x4(fr_to_mont(fr_from_u64x4(POSEIDON2_RC_FULL[r][k])), want);
      fr_to_u64x4(POSEIDON2_H_RC_FULL[r][k], got);
      check("rc_full host", r, got, want);
      fr_to_u64x4(d_full[r][k], got);
      check("rc_full device", r, got, want);
    }
  for (int r = 0; r < POSEIDON2_PARTIAL_ROUNDS; r++) {
    fr_to_u64x4(fr_to_mont(fr_from_u64x4(POSEIDON2_RC_PARTIAL[r])), want);
    fr_to_u64x4(POSEIDON2_H_RC_PARTIAL[r], got);
    check("rc_partial host", r, got, want);
    fr_to_u64x4(d_part[r], got);
    check("rc_partial device", r, got, want);
  }
}

static void test_permutation() {
  PermOut out[NUM_PERM_VECS];
  for (int i = 0; i < NUM_PERM_VECS; i++) {
    permute_std(PERM_VECS[i].in0, PERM_VECS[i].in1, out[i].out0, out[i].out1);
    check("permutation cpu out0", i, out[i].out0, PERM_VECS[i].out0);
    check("permutation cpu out1", i, out[i].out1, PERM_VECS[i].out1);
  }
  run_on_gpu(k_permute, PERM_VECS, out, NUM_PERM_VECS);
  for (int i = 0; i < NUM_PERM_VECS; i++) {
    check("permutation gpu out0", i, out[i].out0, PERM_VECS[i].out0);
    check("permutation gpu out1", i, out[i].out1, PERM_VECS[i].out1);
  }
}

static void test_compress() {
  HashOut out[NUM_COMPRESS_VECS];
  for (int i = 0; i < NUM_COMPRESS_VECS; i++) {
    compress_std(COMPRESS_VECS[i].left, COMPRESS_VECS[i].right, out[i].out);
    check("compress cpu", i, out[i].out, COMPRESS_VECS[i].out);
  }
  run_on_gpu(k_compress, COMPRESS_VECS, out, NUM_COMPRESS_VECS);
  for (int i = 0; i < NUM_COMPRESS_VECS; i++) check("compress gpu", i, out[i].out, COMPRESS_VECS[i].out);
}

int main() {
  test_round_keys();
  test_permutation();
  test_compress();
  if (g_fail) {
    fprintf(stderr, "test_merkle: %d of %d checks failed\n", g_fail, g_checks);
    return 1;
  }
  printf("test_merkle: all %d checks passed (round keys, %d permutation, %d compress vectors; CPU+GPU)\n",
         g_checks, NUM_PERM_VECS, NUM_COMPRESS_VECS);
  return 0;
}
