/* Public C interface of the GPU Poseidon2 Merkle tree module (member 1).
 *
 * Spec: interfaces/zk_interface.json (hash, leaf encoding, tree) and example.json (accounts.json).
 * Usable from C and C++; no CUDA types except where noted.
 */
#ifndef ZKLA_MERKLE_H
#define ZKLA_MERKLE_H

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
};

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
