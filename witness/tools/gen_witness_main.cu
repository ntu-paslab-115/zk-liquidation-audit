// CLI: gen_witness <accounts.json> <witness.bin> [root_hex] [--bench R]
#include "witness.h"

#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <exception>

int main(int argc, char** argv)
{
  if (argc < 3) {
    std::fprintf(stderr, "usage: %s <accounts.json> <witness.bin> [root_hex] [--bench R]\n", argv[0]);
    return 2;
  }
  try {
    uint8_t root[32] = {0};
    bool have_root = false;
    int bench = 0;
    for (int i = 3; i < argc; ++i) {
      if (!std::strcmp(argv[i], "--bench") && i + 1 < argc) bench = std::atoi(argv[++i]);
      else { zkla::parse_hex32(argv[i], root); have_root = true; }
    }
    zkla::AccountsHost h = zkla::load_accounts(argv[1]);
    int bad = zkla::gen_witness_file(h, have_root ? root : nullptr, argv[2]);
    std::printf("n=%d price=%llu block=%llu unhealthy=%d -> %s (%zu bytes)%s\n", h.n, (unsigned long long)h.price,
                (unsigned long long)h.block_number, bad, argv[2], zkla::kHeaderBytes + zkla::witness_body_bytes(h.n),
                have_root ? "" : "  [root left as zero]");

    if (bench > 0) { // kernel-only timing (inputs already on device)
      cudaStream_t s; cudaStreamCreate(&s);
      zkla::DeviceAccounts d(h, s);
      uint8_t* body; int* cnt;
      cudaMalloc(&body, zkla::witness_body_bytes(h.n)); cudaMalloc(&cnt, sizeof(int));
      cudaEvent_t a, b; cudaEventCreate(&a); cudaEventCreate(&b);
      zkla::gen_witness(d.view(), h.price, h.block_number, root, body, cnt, s); // warm-up
      cudaEventRecord(a, s);
      for (int r = 0; r < bench; ++r) zkla::gen_witness(d.view(), h.price, h.block_number, root, body, cnt, s);
      cudaEventRecord(b, s); cudaEventSynchronize(b);
      float ms = 0; cudaEventElapsedTime(&ms, a, b);
      std::printf("kernel avg: %.3f us over %d runs\n", 1000.0f * ms / bench, bench);
      cudaFree(body); cudaFree(cnt); cudaStreamDestroy(s);
    }
    return bad == 0 ? 0 : 3; // 3 = witness written but some account is unhealthy (proof will fail)
  } catch (const std::exception& e) {
    std::fprintf(stderr, "error: %s\n", e.what());
    return 1;
  }
}
