// accounts.json loader. Same validation rules as zkc.Load in the Go reference.
#include "witness.h"

#include <cctype>
#include <fstream>
#include <map>
#include <memory>
#include <sstream>
#include <stdexcept>

namespace zkla {
namespace {

// Minimal JSON value: enough for accounts.json (objects, arrays, strings, integers).
struct JVal {
  enum Kind { Null, Num, Str, Arr, Obj } kind = Null;
  std::string text; // Num: raw digits (may start with '-'); Str: contents
  std::vector<JVal> arr;
  std::map<std::string, JVal> obj;
};

class Parser
{
public:
  explicit Parser(const std::string& s) : s_(s) {}
  JVal parse()
  {
    JVal v = value();
    ws();
    if (i_ != s_.size()) fail("trailing data");
    return v;
  }

private:
  const std::string& s_;
  size_t i_ = 0;

  [[noreturn]] void fail(const std::string& m)
  {
    throw std::runtime_error("accounts.json: " + m + " at offset " + std::to_string(i_));
  }
  void ws()
  {
    while (i_ < s_.size() && std::isspace(static_cast<unsigned char>(s_[i_])))
      ++i_;
  }
  char peek()
  {
    ws();
    if (i_ >= s_.size()) fail("unexpected end");
    return s_[i_];
  }
  void expect(char c)
  {
    if (peek() != c) fail(std::string("expected '") + c + "'");
    ++i_;
  }
  std::string str()
  {
    expect('"');
    std::string out;
    while (i_ < s_.size() && s_[i_] != '"') {
      if (s_[i_] == '\\') fail("escapes not supported");
      out += s_[i_++];
    }
    if (i_ >= s_.size()) fail("unterminated string");
    ++i_;
    return out;
  }
  JVal value()
  {
    JVal v;
    char c = peek();
    if (c == '{') {
      v.kind = JVal::Obj;
      ++i_;
      if (peek() == '}') { ++i_; return v; }
      for (;;) {
        std::string k = str();
        expect(':');
        v.obj[k] = value();
        if (peek() == ',') { ++i_; continue; }
        expect('}');
        return v;
      }
    }
    if (c == '[') {
      v.kind = JVal::Arr;
      ++i_;
      if (peek() == ']') { ++i_; return v; }
      for (;;) {
        v.arr.push_back(value());
        if (peek() == ',') { ++i_; continue; }
        expect(']');
        return v;
      }
    }
    if (c == '"') {
      v.kind = JVal::Str;
      v.text = str();
      return v;
    }
    if (c == '-' || std::isdigit(static_cast<unsigned char>(c))) {
      v.kind = JVal::Num;
      size_t st = i_;
      if (s_[i_] == '-') ++i_;
      while (i_ < s_.size() && std::isdigit(static_cast<unsigned char>(s_[i_])))
        ++i_;
      if (i_ < s_.size() && (s_[i_] == '.' || s_[i_] == 'e' || s_[i_] == 'E')) fail("only integers supported");
      v.text = s_.substr(st, i_ - st);
      return v;
    }
    if (s_.compare(i_, 4, "null") == 0) { i_ += 4; return v; }
    fail("unexpected character");
  }
};

const JVal& field(const JVal& o, const std::string& k)
{
  auto it = o.obj.find(k);
  if (o.kind != JVal::Obj || it == o.obj.end()) throw std::runtime_error("accounts.json: missing field \"" + k + "\"");
  return it->second;
}

// Decimal string (or JSON integer) -> uint64 magnitude + sign. Mirrors zkc.parseU64.
uint64_t parse_u64(const std::string& name, const JVal& v, bool allow_neg, bool* neg_out = nullptr)
{
  if (v.kind != JVal::Str && v.kind != JVal::Num) throw std::runtime_error(name + ": expected a decimal integer");
  const std::string& s = v.text;
  size_t i = 0;
  bool neg = false;
  if (i < s.size() && (s[i] == '-' || s[i] == '+')) neg = s[i++] == '-';
  if (i == s.size()) throw std::runtime_error(name + ": not a decimal integer: \"" + s + "\"");
  unsigned __int128 acc = 0;
  for (; i < s.size(); ++i) {
    if (!std::isdigit(static_cast<unsigned char>(s[i])))
      throw std::runtime_error(name + ": not a decimal integer: \"" + s + "\"");
    acc = acc * 10 + unsigned(s[i] - '0');
    if (acc > UINT64_MAX) throw std::runtime_error(name + ": does not fit in 64 bits");
  }
  if (acc == 0) neg = false; // "-0" is zero
  if (neg && !allow_neg) throw std::runtime_error(name + ": must not be negative");
  if (neg_out) *neg_out = neg;
  return uint64_t(acc);
}

int as_int(const std::string& name, const JVal& v)
{
  if (v.kind != JVal::Num) throw std::runtime_error(name + ": expected an integer");
  return std::stoi(v.text);
}

} // namespace

AccountsHost load_accounts(const std::string& path)
{
  std::ifstream f(path, std::ios::binary);
  if (!f) throw std::runtime_error("cannot open " + path);
  std::stringstream ss;
  ss << f.rdbuf();
  const std::string raw = ss.str();
  JVal root = Parser(raw).parse();

  if (as_int("version", field(root, "version")) != 1) throw std::runtime_error("unsupported version");
  const JVal& dec = field(root, "decimals");
  if (as_int("decimals.collateral", field(dec, "collateral")) != 6 || as_int("decimals.size", field(dec, "size")) != 6 ||
      as_int("decimals.price", field(dec, "price")) != 6)
    throw std::runtime_error("decimals must all be 6");
  if (as_int("maintenance_margin_bps", field(root, "maintenance_margin_bps")) != 500)
    throw std::runtime_error("maintenance_margin_bps must be 500");

  const int n = as_int("n", field(root, "n"));
  if (n < 1 || (n & (n - 1)) != 0 || n > (1 << 16)) throw std::runtime_error("n must be a power of two, at most 65536");
  const JVal& accs = field(root, "accounts");
  if (accs.kind != JVal::Arr) throw std::runtime_error("accounts must be an array");
  if (accs.arr.size() > size_t(n)) throw std::runtime_error("more accounts than n");

  AccountsHost h;
  h.n = n;
  h.price = parse_u64("price", field(root, "price"), false);
  h.block_number = parse_u64("block_number", field(root, "block_number"), false);
  h.id.resize(n);
  h.collateral.assign(n, 0);
  h.size_abs.assign(n, 0);
  h.entry_price.assign(n, 0);
  h.is_short.assign(n, 0);
  for (int i = 0; i < n; ++i)
    h.id[i] = uint64_t(i); // padding: zero account with id = index

  for (size_t i = 0; i < accs.arr.size(); ++i) {
    const JVal& a = accs.arr[i];
    const std::string tag = "account " + std::to_string(i) + ": ";
    try {
      if (parse_u64("id", field(a, "id"), false) != i) throw std::runtime_error("id must equal its index");
      h.collateral[i] = parse_u64("collateral", field(a, "collateral"), false);
      bool neg = false;
      h.size_abs[i] = parse_u64("size", field(a, "size"), true, &neg);
      h.is_short[i] = neg ? 1 : 0;
      h.entry_price[i] = parse_u64("entry_price", field(a, "entry_price"), false);
    } catch (const std::exception& e) {
      throw std::runtime_error(tag + e.what());
    }
  }
  return h;
}

void parse_hex32(const std::string& hex_in, uint8_t out[32])
{
  std::string hex = hex_in;
  if (hex.rfind("0x", 0) == 0) hex = hex.substr(2);
  if (hex.size() != 64) throw std::runtime_error("root must be 64 hex characters");
  auto nib = [](char c) -> int {
    if (c >= '0' && c <= '9') return c - '0';
    if (c >= 'a' && c <= 'f') return c - 'a' + 10;
    if (c >= 'A' && c <= 'F') return c - 'A' + 10;
    throw std::runtime_error("root: bad hex character");
  };
  for (int i = 0; i < 32; ++i)
    out[i] = uint8_t(nib(hex[2 * i]) << 4 | nib(hex[2 * i + 1]));
}

void witness_header(int n, uint8_t out[kHeaderBytes])
{
  const uint32_t v[3] = {uint32_t(kNbPublic), uint32_t(kElemsPerAccount * n), uint32_t(kNbPublic + kElemsPerAccount * n)};
  for (int k = 0; k < 3; ++k)
    for (int b = 0; b < 4; ++b)
      out[4 * k + b] = uint8_t(v[k] >> (24 - 8 * b));
}

} // namespace zkla
