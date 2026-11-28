// CLI: the whole CPU path from accounts.json to witness.bin (root from the CPU Merkle tree, body from the
// CPU witness generation), so the output can be checked independently with witness/tools/verify_witness.py.
//
// usage: cpu_gen_witness <accounts.json> <witness.bin>
//   threads: OMP_NUM_THREADS. Exit code: 0 = all accounts healthy, 3 = written but some account is
//   unhealthy (the proof will fail), 1 = error. Same codes as member 2's gen_witness.
#include <cstdio>
#include <exception>
#include <fstream>
#include <stdexcept>
#include <string>
#include <vector>

#include "cpu_baseline.h"
#include "witness.h"  // member 2's accounts.json loader (zkla::load_accounts: validation and padding)

int main(int argc, char** argv) {
  if (argc != 3) {
    fprintf(stderr, "usage: %s <accounts.json> <witness.bin>\n", argv[0]);
    return 2;
  }
  try {
    const zkla::AccountsHost h = zkla::load_accounts(argv[1]);
    const zkla::cpu::AccountsView v = {h.id.data(), h.collateral.data(), h.size_abs.data(), h.entry_price.data(),
                                       h.is_short.data()};
    const size_t n = size_t(h.n);

    std::vector<zkla::cpu::Fr> tree(2 * n - 1);
    if (zkla::cpu::build_merkle_cpu(v, uint32_t(n), tree.data(), zkla::cpu::MerkleVariant::Omp) != zkla::cpu::CPU_OK)
      throw std::runtime_error("build_merkle_cpu failed");
    uint8_t root[32];
    zkla::cpu::fr_to_be32(tree.back(), root);

    std::vector<uint8_t> file(zkla::cpu::kWitnessHeaderBytes + zkla::cpu::witness_body_bytes_cpu(n));
    zkla::cpu::witness_header_cpu(n, file.data());
    const long long bad = zkla::cpu::build_witness_cpu(v, n, h.price, h.block_number, root,
                                                       file.data() + zkla::cpu::kWitnessHeaderBytes,
                                                       zkla::cpu::WitnessVariant::Omp);
    if (bad < 0) throw std::runtime_error("build_witness_cpu failed");

    std::ofstream f(argv[2], std::ios::binary);
    if (!f || !f.write(reinterpret_cast<const char*>(file.data()), std::streamsize(file.size())))
      throw std::runtime_error(std::string("cannot write ") + argv[2]);

    printf("n=%zu price=%llu block=%llu unhealthy=%lld root=", n, (unsigned long long)h.price,
           (unsigned long long)h.block_number, bad);
    for (uint8_t b : root) printf("%02x", b);
    printf(" -> %s (%zu bytes)\n", argv[2], file.size());
    return bad == 0 ? 0 : 3;
  } catch (const std::exception& e) {
    fprintf(stderr, "error: %s\n", e.what());
    return 1;
  }
}
