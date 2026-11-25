// accounts.json -> Account array (format: example.json at the repo root; limits: zk_interface.json).
//
// Contains a minimal JSON parser written for this module (no third-party code). It parses all of
// JSON's syntax so key order, whitespace and extra fields do not matter, but keeps numbers as their
// raw text: amounts must be converted to integers exactly, never through double.
//
// Validation rules (spec + choices marked "choice"):
//   - "version" == 1, "n" a power of two with 1 <= n <= 2^16 (ids are < 2^16, so n cannot be larger)
//   - every account has "id" (JSON integer) and "collateral", "size", "entry_price" (decimal strings)
//   - collateral, |size|, entry_price < 2^64; only "size" may be negative ("-" sign)
//   - choice: each account goes to index id, so "accounts" may be in any order and may skip ids;
//     a duplicate id or id >= n is an error
//   - missing accounts are padded as zero accounts with id = index (spec)
//   - other fields (price, decimals, ...) are not used by the Merkle tree and only syntax-checked
//   TODO(待確認: 組內是否規定 accounts 一定照 id 排序且連續；目前兩種都接受)
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <sstream>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

#include "merkle.h"

namespace {

// Error with a MERKLE_ERR_* code; caught at the C API boundary.
struct MerkleError : std::runtime_error {
  int code;
  MerkleError(int c, const std::string& msg) : std::runtime_error(msg), code(c) {}
};

[[noreturn]] void invalid(const std::string& msg) { throw MerkleError(MERKLE_ERR_INVALID, msg); }

// ---- minimal JSON ------------------------------------------------------------------------------
struct JVal {
  enum Kind { NUL, BOOL, NUM, STR, ARR, OBJ } kind = NUL;
  bool b = false;
  std::string s;  // STR: decoded string; NUM: the number exactly as written
  std::vector<JVal> arr;
  std::vector<std::pair<std::string, JVal>> obj;

  const JVal* get(const char* key) const {  // object member or nullptr
    for (const auto& kv : obj)
      if (kv.first == key) return &kv.second;
    return nullptr;
  }
};

class JsonParser {
 public:
  JsonParser(const char* text, size_t len) : beg_(text), p_(text), end_(text + len) {}

  JVal parse_document() {
    JVal v = value(0);
    ws();
    if (p_ != end_) fail("unexpected data after the JSON value");
    return v;
  }

 private:
  const char *beg_, *p_, *end_;
  static const int kMaxDepth = 64;

  [[noreturn]] void fail(const std::string& msg) {
    throw MerkleError(MERKLE_ERR_PARSE, "JSON parse error at byte " + std::to_string(p_ - beg_) + ": " + msg);
  }
  void ws() {
    while (p_ < end_ && (*p_ == ' ' || *p_ == '\t' || *p_ == '\n' || *p_ == '\r')) p_++;
  }
  bool eat(char c) {
    ws();
    if (p_ < end_ && *p_ == c) {
      p_++;
      return true;
    }
    return false;
  }
  void expect(char c) {
    if (!eat(c)) fail(std::string("expected '") + c + "'");
  }
  bool literal(const char* w) {
    size_t n = strlen(w);
    if ((size_t)(end_ - p_) >= n && memcmp(p_, w, n) == 0) {
      p_ += n;
      return true;
    }
    return false;
  }

  JVal value(int depth) {
    if (depth > kMaxDepth) fail("nesting too deep");
    ws();
    if (p_ >= end_) fail("unexpected end of input");
    JVal v;
    char c = *p_;
    if (c == '{') {
      p_++;
      v.kind = JVal::OBJ;
      if (eat('}')) return v;
      do {
        ws();
        if (p_ >= end_ || *p_ != '"') fail("expected a string key");
        std::string key = string();
        if (v.get(key.c_str())) fail("duplicate key \"" + key + "\"");
        expect(':');
        v.obj.emplace_back(std::move(key), value(depth + 1));
      } while (eat(','));
      expect('}');
    } else if (c == '[') {
      p_++;
      v.kind = JVal::ARR;
      if (eat(']')) return v;
      do v.arr.push_back(value(depth + 1));
      while (eat(','));
      expect(']');
    } else if (c == '"') {
      v.kind = JVal::STR;
      v.s = string();
    } else if (c == '-' || (c >= '0' && c <= '9')) {
      v.kind = JVal::NUM;
      v.s = number();
    } else if (literal("true")) {
      v.kind = JVal::BOOL;
      v.b = true;
    } else if (literal("false")) {
      v.kind = JVal::BOOL;
    } else if (literal("null")) {
      v.kind = JVal::NUL;
    } else {
      fail("unexpected character");
    }
    return v;
  }

  // JSON number grammar: -?(0|[1-9][0-9]*)(.[0-9]+)?([eE][+-]?[0-9]+)?  -> raw text
  std::string number() {
    const char* s = p_;
    auto digits = [&] {
      const char* d = p_;
      while (p_ < end_ && *p_ >= '0' && *p_ <= '9') p_++;
      if (p_ == d) fail("expected a digit");
    };
    if (*p_ == '-') p_++;
    if (p_ < end_ && *p_ == '0') p_++;
    else digits();
    if (p_ < end_ && *p_ == '.') {
      p_++;
      digits();
    }
    if (p_ < end_ && (*p_ == 'e' || *p_ == 'E')) {
      p_++;
      if (p_ < end_ && (*p_ == '+' || *p_ == '-')) p_++;
      digits();
    }
    return std::string(s, p_);
  }

  std::string string() {
    p_++;  // opening quote
    std::string out;
    while (true) {
      if (p_ >= end_) fail("unterminated string");
      char c = *p_++;
      if (c == '"') return out;
      if ((unsigned char)c < 0x20) fail("control character in string");
      if (c != '\\') {
        out += c;
        continue;
      }
      if (p_ >= end_) fail("unterminated escape");
      switch (char e = *p_++) {
        case '"': case '\\': case '/': out += e; break;
        case 'b': out += '\b'; break;
        case 'f': out += '\f'; break;
        case 'n': out += '\n'; break;
        case 'r': out += '\r'; break;
        case 't': out += '\t'; break;
        // \uXXXX never appears in accounts.json; reject rather than decode it half-correctly.
        case 'u': fail("\\u escapes are not supported");
        default: fail("invalid escape");
      }
    }
  }
};

// ---- integer conversion (exact, no floating point) ---------------------------------------------
// Decimal digits -> uint64, rejecting empty strings, non-digits and values >= 2^64.
uint64_t parse_u64_digits(const std::string& t, const std::string& what) {
  if (t.empty()) invalid(what + ": empty number");
  uint64_t v = 0;
  for (char c : t) {
    if (c < '0' || c > '9') invalid(what + ": not a decimal integer: \"" + t + "\"");
    uint64_t d = (uint64_t)(c - '0');
    if (v > (UINT64_MAX - d) / 10) invalid(what + ": value >= 2^64: \"" + t + "\"");
    v = v * 10 + d;
  }
  return v;
}

const JVal& field(const JVal& obj, const char* key, const std::string& where) {
  const JVal* v = obj.get(key);
  if (!v) invalid(where + ": missing \"" + key + "\"");
  return *v;
}

// A JSON integer (number token without sign, fraction or exponent), e.g. "id", "n".
uint64_t json_uint(const JVal& v, const std::string& what) {
  if (v.kind != JVal::NUM) invalid(what + ": expected a JSON number");
  return parse_u64_digits(v.s, what);
}

// An unsigned amount written as a decimal string, e.g. "collateral": "500000000".
uint64_t json_amount(const JVal& v, const std::string& what) {
  if (v.kind != JVal::STR) invalid(what + ": expected a decimal string");
  return parse_u64_digits(v.s, what);
}

// The signed "size" string -> (|size|, is_short). "-0" counts as 0, not short.
void json_size(const JVal& v, const std::string& what, uint64_t& abs, uint32_t& is_short) {
  if (v.kind != JVal::STR) invalid(what + ": expected a decimal string");
  bool neg = !v.s.empty() && v.s[0] == '-';
  abs = parse_u64_digits(neg ? v.s.substr(1) : v.s, what);
  is_short = (neg && abs != 0) ? 1u : 0u;
}

std::vector<Account> accounts_from_json(const JVal& root, uint32_t& n_out) {
  if (root.kind != JVal::OBJ) invalid("top level must be an object");

  uint64_t version = json_uint(field(root, "version", "top level"), "version");
  if (version != 1) invalid("unsupported version " + std::to_string(version) + " (expected 1)");

  uint64_t n = json_uint(field(root, "n", "top level"), "n");
  if (n == 0 || (n & (n - 1)) != 0) invalid("n = " + std::to_string(n) + " is not a power of two");
  if (n > (1u << 16)) invalid("n = " + std::to_string(n) + " > 2^16 (ids must be < 2^16)");

  const JVal& list = field(root, "accounts", "top level");
  if (list.kind != JVal::ARR) invalid("\"accounts\" must be an array");
  if (list.arr.size() > n) invalid("more accounts than n");

  // Padding: start with zero accounts whose id = index, then overwrite the listed ones.
  std::vector<Account> acc(n);
  for (uint64_t i = 0; i < n; i++) acc[i] = Account{0, 0, 0, (uint32_t)i, 0};
  std::vector<bool> seen(n, false);

  for (size_t k = 0; k < list.arr.size(); k++) {
    const JVal& a = list.arr[k];
    std::string where = "accounts[" + std::to_string(k) + "]";
    if (a.kind != JVal::OBJ) invalid(where + ": must be an object");
    uint64_t id = json_uint(field(a, "id", where), where + ".id");
    if (id >= n) invalid(where + ": id " + std::to_string(id) + " >= n");
    if (seen[id]) invalid(where + ": duplicate id " + std::to_string(id));
    seen[id] = true;

    Account& x = acc[id];
    x.id = (uint32_t)id;
    x.collateral = json_amount(field(a, "collateral", where), where + ".collateral");
    x.entry_price = json_amount(field(a, "entry_price", where), where + ".entry_price");
    json_size(field(a, "size", where), where + ".size", x.size_abs, x.is_short);
  }
  n_out = (uint32_t)n;
  return acc;
}

void set_err(char* err, size_t err_len, const char* msg) {
  if (err && err_len) snprintf(err, err_len, "%s", msg);
}

}  // namespace

extern "C" int merkle_parse_accounts(const char* json, size_t json_len, Account** accounts, uint32_t* n, char* err,
                                     size_t err_len) {
  if (accounts) *accounts = nullptr;
  if (!json || !accounts || !n) {
    set_err(err, err_len, "merkle_parse_accounts: NULL argument");
    return MERKLE_ERR_INVALID;
  }
  try {
    JVal root = JsonParser(json, json_len).parse_document();
    uint32_t count = 0;
    std::vector<Account> acc = accounts_from_json(root, count);
    Account* out = (Account*)malloc(sizeof(Account) * count);
    if (!out) throw MerkleError(MERKLE_ERR_ALLOC, "out of memory");
    memcpy(out, acc.data(), sizeof(Account) * count);
    *accounts = out;
    *n = count;
    set_err(err, err_len, "");
    return MERKLE_OK;
  } catch (const MerkleError& e) {
    set_err(err, err_len, e.what());
    return e.code;
  } catch (const std::bad_alloc&) {
    set_err(err, err_len, "out of memory");
    return MERKLE_ERR_ALLOC;
  }
}

extern "C" int merkle_load_accounts(const char* path, Account** accounts, uint32_t* n, char* err, size_t err_len) {
  if (accounts) *accounts = nullptr;
  if (!path) {
    set_err(err, err_len, "merkle_load_accounts: NULL path");
    return MERKLE_ERR_INVALID;
  }
  std::ifstream f(path, std::ios::binary);
  if (!f) {
    set_err(err, err_len, (std::string("cannot open ") + path).c_str());
    return MERKLE_ERR_IO;
  }
  std::stringstream ss;
  ss << f.rdbuf();
  std::string text = ss.str();
  return merkle_parse_accounts(text.data(), text.size(), accounts, n, err, err_len);
}
