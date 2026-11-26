/* Public C interface of the GPU Poseidon2 Merkle tree module (member 1).
 *
 * Spec: interfaces/zk_interface.json (hash, leaf encoding, tree) and example.json (accounts.json).
 * Usable from C and C++. Needs the CUDA runtime headers (for cudaStream_t) but no CUDA compiler.
 */
#ifndef ZKLA_MERKLE_H
#define ZKLA_MERKLE_H

#include <cuda_runtime_api.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* One BN254 field element in the hand-off format between modules: standard (non-Montgomery)
 * form, 4 x uint64_t little-endian limbs (limb[0] = least significant 64 bits). */
typedef struct {
  uint64_t limb[4];
} Fr;

/* One account = one entry of "accounts" in accounts.json. 32 bytes so a warp's loads coalesce.
 * "size" is stored as |size| + sign flag: the spec allows |size| up to 2^64 - 1, which int64_t
 * cannot hold, and the leaf encoding (pack) uses exactly these two fields.
 * TODO(待確認: 成員 2 的 witness kernel 是否共用這個定義，放到 interfaces/ 底下的共用 header) */
typedef struct {
  uint64_t collateral;  /* "collateral" */
  uint64_t size_abs;    /* |"size"| */
  uint64_t entry_price; /* "entry_price" */
  uint32_t id;          /* "id" (< 2^16) */
  uint32_t is_short;    /* "size" < 0 ? 1 : 0 */
} Account;

/* Error codes (0 = success). */
enum {
  MERKLE_OK = 0,
  MERKLE_ERR_IO = 1,      /* file could not be read */
  MERKLE_ERR_PARSE = 2,   /* not valid JSON */
  MERKLE_ERR_INVALID = 3, /* valid JSON but violates the accounts.json format or limits */
  MERKLE_ERR_ALLOC = 4,   /* out of host memory */
  MERKLE_ERR_CUDA = 5,    /* a CUDA call failed (launch, device allocation, copy, ...) */
};

/* Spec limit: ids are < 2^16, so a tree has at most 2^16 leaves. */
#define MERKLE_MAX_N (1u << 16)

/* ---- tree building (src/merkle_api.cu) ---------------------------------------------------------
 * Tree layout of d_tree / h_tree: 2n - 1 nodes, level by level: the n leaves first, then n/2
 * level-1 nodes, ..., the root last (index 2n - 2). Every node in standard form.
 *
 * build_merkle: device memory in and out, for the pipeline (member 4).
 *   d_accounts: exactly n accounts in device memory, already padded (account i has id i).
 *   n:          a power of two, 1 <= n <= MERKLE_MAX_N.
 *   d_tree:     device memory for 2n - 1 Fr, allocated by the caller.
 * Only enqueues work on `stream`: no synchronization, no allocation, so it can overlap with other
 * work. Errors in the arguments or in launching are returned; errors during execution surface at
 * the caller's next synchronization. Account contents are not checked here (no extra pass over
 * device memory): use build_merkle_host or merkle_load_accounts to validate.
 * TODO(待確認: 成員 4 是否同意這個介面；成員 3/5 是否需要 Merkle 路徑) */
int build_merkle(const Account* d_accounts, uint32_t n, Fr* d_tree, cudaStream_t stream);

/* Accounts in SoA layout (one device array per field), the layout of member 2's witness module:
 * same fields, types and order as zkla::AccountsDev in witness/include/witness.h, so the pipeline
 * can build the tree from the same device copy the witness kernel reads:
 *   const zkla::AccountsDev& v = dacc.view();
 *   MerkleAccountsSoA s = {v.id, v.collateral, v.size_abs, v.entry_price, v.is_short};
 *   build_merkle_soa(&s, (uint32_t)v.n, d_tree, stream);
 * Element i of every array is account i (padded, id[i] == i). Required, as for build_merkle and not
 * checked on the device: id[i] < 2^16 and is_short[i] is 0 or 1 (both hold for accounts loaded by
 * zkla::load_accounts or merkle_load_accounts); otherwise the pack, and so the root, is wrong.
 * TODO(待確認: 成員 2 — 共用的帳戶定義要放哪個 header（interfaces/ 底下？）；定案後改成直接用那份定義) */
typedef struct {
  const uint64_t* id;
  const uint64_t* collateral;
  const uint64_t* size_abs;
  const uint64_t* entry_price;
  const uint8_t* is_short;
} MerkleAccountsSoA;

/* build_merkle_soa: same as build_merkle, from SoA device arrays. The pointers inside *d_accounts are
 * device memory; the struct itself is read on the host during the call (it may be a local variable). */
int build_merkle_soa(const MerkleAccountsSoA* d_accounts, uint32_t n, Fr* d_tree, cudaStream_t stream);

/* build_merkle_host: host memory in and out, synchronous, for tests and comparisons (member 6).
 *   h_accounts: exactly n accounts in host memory, already padded. Checked on the host first:
 *               id == index, is_short is 0 or 1.
 *   h_root:     receives the root.
 *   h_tree:     optional (may be NULL): receives all 2n - 1 nodes.
 * Uses the current CUDA device; allocates and frees its own device memory. */
int build_merkle_host(const Account* h_accounts, uint32_t n, Fr* h_root, Fr* h_tree);

/* ---- accounts.json -> Account array (src/io.cpp, host only) -----------------------------------
 * On success returns MERKLE_OK, *n = "n" and *accounts = malloc'd array of exactly n entries,
 * indexed by id: missing accounts are padded as zero accounts with id = index (spec "Padding").
 * Free it with free(). On failure returns an error code, *accounts = NULL, and if err != NULL
 * writes a message into err (at most err_len bytes, NUL-terminated). */
int merkle_load_accounts(const char* path, Account** accounts, uint32_t* n, char* err, size_t err_len);

/* Same, from a JSON text in memory (json need not be NUL-terminated). */
int merkle_parse_accounts(const char* json, size_t json_len, Account** accounts, uint32_t* n, char* err,
                          size_t err_len);

#ifdef __cplusplus
}
#endif

#endif /* ZKLA_MERKLE_H */
