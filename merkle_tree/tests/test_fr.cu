// Test BN254 field arithmetic (include/fr.cuh) against Python big-integer results.
//
// For every case (a, b) from fr_vectors.h, compute on the GPU (one thread per case) and on the CPU
// (same __host__ __device__ code):
//   a~ = to_mont(a), b~ = to_mont(b)                   check a~ == a*R mod p
//   from_mont(a~ + b~), from_mont(a~ - b~)            check == a+b, a-b mod p
//   from_mont(mont_mul(a~, b~))                       check == a*b mod p
//   add / sub directly on standard form               check == a+b, a-b mod p
// Exit code 0 = all passed.
#include <cstdio>
#include <cstring>
#include <vector>

#include "fr.cuh"
#include "fr_vectors.h"

#define CUDA_CHECK(x)                                                                    \
  do {                                                                                   \
    cudaError_t e_ = (x);                                                                \
    if (e_ != cudaSuccess) {                                                             \
      fprintf(stderr, "%s:%d: %s: %s\n", __FILE__, __LINE__, #x, cudaGetErrorString(e_)); \
      return 1;                                                                          \
    }                                                                                    \
  } while (0)

// Results of one case, in hand-off layout.
struct FrOut {
  uint64_t a_mont[4], add_m[4], sub_m[4], mul_m[4], add_s[4], sub_s[4];
};

__host__ __device__ void run_case(const FrCase& c, FrOut& o) {
  fr_t a = fr_from_u64x4(c.a), b = fr_from_u64x4(c.b);
  fr_t am = fr_to_mont(a), bm = fr_to_mont(b);
  fr_to_u64x4(am, o.a_mont);  // raw Montgomery representation, compared with a*R mod p
  fr_to_u64x4(fr_from_mont(fr_add(am, bm)), o.add_m);
  fr_to_u64x4(fr_from_mont(fr_sub(am, bm)), o.sub_m);
  fr_to_u64x4(fr_from_mont(fr_mont_mul(am, bm)), o.mul_m);
  fr_to_u64x4(fr_add(a, b), o.add_s);
  fr_to_u64x4(fr_sub(a, b), o.sub_s);
}

__global__ void k_run(const FrCase* cases, FrOut* out, int n) {
  int i = blockIdx.x * blockDim.x + threadIdx.x;
  if (i < n) run_case(cases[i], out[i]);
}

static int g_fail = 0;

static void check(const char* where, const char* what, int i, const uint64_t got[4], const uint64_t want[4]) {
  if (memcmp(got, want, 4 * sizeof(uint64_t)) == 0) return;
  if (g_fail++ < 10)
    fprintf(stderr, "FAIL %s %s case %d: got %016llx..%016llx want %016llx..%016llx\n", where, what, i,
            (unsigned long long)got[3], (unsigned long long)got[0], (unsigned long long)want[3],
            (unsigned long long)want[0]);
}

static void check_all(const char* where, const std::vector<FrOut>& out) {
  for (int i = 0; i < FR_NUM_CASES; i++) {
    const FrCase& c = FR_CASES[i];
    const FrOut& o = out[i];
    check(where, "to_mont", i, o.a_mont, c.a_mont);
    check(where, "add(mont)", i, o.add_m, c.add);
    check(where, "sub(mont)", i, o.sub_m, c.sub);
    check(where, "mont_mul", i, o.mul_m, c.mul);
    check(where, "add(std)", i, o.add_s, c.add);
    check(where, "sub(std)", i, o.sub_s, c.sub);
  }
}

int main() {
  // 1. Hard-coded constants in fr.cuh == Python
  {
    uint64_t v[4];
    const fr_t P = FR_P_INIT, R2 = FR_R2_INIT;
    fr_to_u64x4(P, v);
    check("const", "P", 0, v, PY_P);
    fr_to_u64x4(R2, v);
    check("const", "R2", 0, v, PY_R2);
    fr_to_u64x4(fr_one_mont(), v);
    check("const", "ONE_MONT", 0, v, PY_ONE_MONT);
    if (FR_PINV != PY_PINV) {
      fprintf(stderr, "FAIL const PINV\n");
      g_fail++;
    }
  }

  // 2. CPU
  std::vector<FrOut> out(FR_NUM_CASES);
  for (int i = 0; i < FR_NUM_CASES; i++) run_case(FR_CASES[i], out[i]);
  check_all("cpu", out);

  // 3. GPU
  FrCase* d_cases;
  FrOut* d_out;
  CUDA_CHECK(cudaMalloc(&d_cases, sizeof(FrCase) * FR_NUM_CASES));
  CUDA_CHECK(cudaMalloc(&d_out, sizeof(FrOut) * FR_NUM_CASES));
  CUDA_CHECK(cudaMemcpy(d_cases, FR_CASES, sizeof(FrCase) * FR_NUM_CASES, cudaMemcpyHostToDevice));
  CUDA_CHECK(cudaMemset(d_out, 0, sizeof(FrOut) * FR_NUM_CASES));
  k_run<<<(FR_NUM_CASES + 255) / 256, 256>>>(d_cases, d_out, FR_NUM_CASES);
  CUDA_CHECK(cudaGetLastError());
  CUDA_CHECK(cudaDeviceSynchronize());
  std::fill(out.begin(), out.end(), FrOut{});
  CUDA_CHECK(cudaMemcpy(out.data(), d_out, sizeof(FrOut) * FR_NUM_CASES, cudaMemcpyDeviceToHost));
  cudaFree(d_cases);
  cudaFree(d_out);
  check_all("gpu", out);

  if (g_fail) {
    fprintf(stderr, "test_fr: %d mismatches\n", g_fail);
    return 1;
  }
  printf("test_fr: %d cases x 6 ops passed on CPU and GPU\n", FR_NUM_CASES);
  return 0;
}
