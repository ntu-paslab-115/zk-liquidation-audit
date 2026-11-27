// Tests: margin arithmetic vs Python big-int vectors, Go test vectors (zk_interface.json),
// GPU output == CPU reference bytes, and witness.bin header.
#include "../src/margin.cuh"
#include "witness.h"

#include <cstdio>
#include <cstring>
#include <random>

using namespace zkla;

static int failures = 0;
#define CHECK(cond, ...)                                                                                               \
  do {                                                                                                                 \
    if (!(cond)) {                                                                                                     \
      ++failures;                                                                                                      \
      std::printf("FAIL %s:%d: ", __FILE__, __LINE__);                                                                 \
      std::printf(__VA_ARGS__);                                                                                        \
      std::printf("\n");                                                                                               \
    }                                                                                                                  \
  } while (0)

struct MarginVec {
  uint64_t coll, size; int sh; uint64_t entry, price; uint64_t limbs[4];
};

// Generated with Python big integers: margin mod 2^256, little-endian limbs.
static const MarginVec kMargin[] = {
  {18446744073709551615uLL, 18446744073709551615uLL, 0, 18446744073709551615uLL, 1uLL, {0xfffffffdabf3cfd4ULL, 0x00000002540c573bULL, 0xffffffffffffd8f0ULL, 0xffffffffffffffffULL}},
  {0uLL, 18446744073709551615uLL, 0, 18446744073709551615uLL, 18446744073709551614uLL, {0x0000000000002328ULL, 0xffffffffffffdeccULL, 0xfffffffffffffe0bULL, 0xffffffffffffffffULL}},
  {0uLL, 18446744073709551615uLL, 1, 1uLL, 18446744073709551615uLL, {0xffffffffffffafecULL, 0x0000000000007917ULL, 0xffffffffffffd6fcULL, 0xffffffffffffffffULL}},
  {18446744073709551615uLL, 18446744073709551615uLL, 1, 0uLL, 18446744073709551615uLL, {0xfffffffdabf3f2fcULL, 0x00000002540c3607ULL, 0xffffffffffffd6fcULL, 0xffffffffffffffffULL}},
  {1uLL, 1500000uLL, 0, 1950000000uLL, 2000000000uLL, {0xf59776fb9680e400ULL, 0xffffffffffffffffULL, 0xffffffffffffffffULL, 0xffffffffffffffffULL}},
  {500000000uLL, 1500000uLL, 0, 1950000000uLL, 2000000000uLL, {0x3afb087b87690000ULL, 0x0000000000000000ULL, 0x0000000000000000ULL, 0x0000000000000000ULL}},
  {200000000uLL, 800000uLL, 1, 2010000000uLL, 2000000000uLL, {0x11c37937e0800000ULL, 0x0000000000000000ULL, 0x0000000000000000ULL, 0x0000000000000000ULL}},
  {0uLL, 18446744073709551615uLL, 1, 18446744073709551615uLL, 0uLL, {0x0000000000002710ULL, 0xffffffffffffb1e0ULL, 0x000000000000270fULL, 0x0000000000000000ULL}},
  {123uLL, 0uLL, 0, 0uLL, 18446744073709551615uLL, {0x0000011e61b68c00ULL, 0x0000000000000000ULL, 0x0000000000000000ULL, 0x0000000000000000ULL}},
  {5uLL, 7uLL, 1, 100uLL, 100uLL, {0x0000000ba4361cd0ULL, 0x0000000000000000ULL, 0x0000000000000000ULL, 0x0000000000000000ULL}},
};

static void test_margin()
{
  for (const auto& v : kMargin) {
    I256 m = margin_scaled(v.coll, v.size, uint8_t(v.sh), v.entry, v.price);
    CHECK(std::memcmp(m.w, v.limbs, sizeof m.w) == 0, "margin mismatch coll=%llu size=%llu sh=%d",
          (unsigned long long)v.coll, (unsigned long long)v.size, v.sh);
  }
}

static void test_go_vectors(const char* dir)
{
  // accounts_example.json: both accounts healthy (margin 4.25e18 and 1.28e18).
  std::string p = std::string(dir) + "/accounts_example.json";
  AccountsHost h = load_accounts(p);
  CHECK(h.n == 2 && h.price == 2000000000ULL && h.block_number == 123, "header fields");
  CHECK(h.is_short[0] == 0 && h.is_short[1] == 1 && h.size_abs[1] == 800000, "sign parsing");
  std::vector<uint8_t> cpu;
  CHECK(gen_witness_cpu(h, nullptr, cpu) == 0, "expected 0 unhealthy");

  // accounts_example_n4.json: padding with zero accounts, id = index.
  AccountsHost h4 = load_accounts(std::string(dir) + "/accounts_example_n4.json");
  CHECK(h4.n == 4 && h4.id[3] == 3 && h4.collateral[3] == 0, "padding");
}

static AccountsHost random_accounts(int n, uint32_t seed)
{
  std::mt19937_64 rng(seed);
  AccountsHost h;
  h.n = n;
  h.price = 2000000000ULL;
  h.block_number = 0x0123456789abcdefULL;
  h.id.resize(n); h.collateral.resize(n); h.size_abs.resize(n); h.entry_price.resize(n); h.is_short.resize(n);
  for (int i = 0; i < n; ++i) {
    h.id[i] = uint64_t(i);
    h.collateral[i] = (i % 97 == 0) ? rng() : rng() % 1000000000ULL;
    h.size_abs[i] = (i % 89 == 0) ? rng() : rng() % 5000000ULL;
    h.entry_price[i] = 1800000000ULL + rng() % 400000000ULL;
    h.is_short[i] = uint8_t(rng() & 1);
  }
  return h;
}

static void test_gpu_matches_cpu(int n, Kernel k)
{
  AccountsHost h = random_accounts(n, 1234u + n);
  uint8_t root[32];
  for (int i = 0; i < 32; ++i) root[i] = uint8_t(0xA0 + i);

  std::vector<uint8_t> cpu;
  int cpu_bad = gen_witness_cpu(h, root, cpu);

  const char* path = "test_witness_out.bin";
  int gpu_bad = gen_witness_file(h, root, path, k);
  FILE* f = std::fopen(path, "rb");
  std::vector<uint8_t> file(kHeaderBytes + cpu.size() + 1);
  size_t got = f ? std::fread(file.data(), 1, file.size(), f) : 0;
  if (f) std::fclose(f);

  CHECK(got == kHeaderBytes + cpu.size(), "n=%d file size %zu", n, got);
  CHECK(std::memcmp(file.data() + kHeaderBytes, cpu.data(), cpu.size()) == 0, "%s n=%d GPU body != CPU body", kernel_name(k), n);
  CHECK(gpu_bad == cpu_bad, "%s n=%d unhealthy gpu=%d cpu=%d", kernel_name(k), n, gpu_bad, cpu_bad);
  uint8_t hdr[kHeaderBytes];
  witness_header(n, hdr);
  CHECK(std::memcmp(file.data(), hdr, kHeaderBytes) == 0, "header");
  std::printf("%-9s n=%-6d unhealthy=%d\n", kernel_name(k), n, gpu_bad);
}

int main(int argc, char** argv)
{
  const char* vec_dir = argc > 1 ? argv[1] : "../../interfaces/test_vectors";
  test_margin();
  test_go_vectors(vec_dir);
  for (Kernel k : {Kernel::Naive, Kernel::Coalesced, Kernel::Staged})
    for (int n : {1, 2, 4, 100, 1024, 1 << 16}) // 100: not a multiple of the block tile
      test_gpu_matches_cpu(n, k);
  std::printf(failures ? "%d FAILURES\n" : "ALL PASS\n", failures);
  return failures ? 1 : 0;
}
