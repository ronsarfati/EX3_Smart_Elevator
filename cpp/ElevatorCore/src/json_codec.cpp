// Python: elevator/files/strict_json.py, config_validator.py, message_validator.py (D25), the from_wire
// constructors of elevator/domain, and the to_wire / snapshot / tables methods of elevator/core.
//
// Why a hand-written parser in front of ArduinoJson: ArduinoJson's deserializeJson is deliberately
// lenient (it accepts single quotes, unquoted keys, comments, leading zeros and trailing text, and keeps
// the last of two duplicate keys), and its decimal parser is not correctly rounded (it can be one ulp away
// from strtod). The contract needs strict JSON (K§2, D25) and D16 needs Python's exact doubles (a 0.0005 s
// input must round like Python). So StrictParser checks the syntax and converts numbers itself, and
// ArduinoJson is used for what it does well: the in-memory document and the serialization.
#include "json_codec.h"

#include <algorithm>
#include <cerrno>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <initializer_list>
#include <limits>

namespace elevator {

namespace {

// ===================================================================================== strict parser

// Nesting limit: the deepest contract object is 6 levels (alloc_cli command > config > building >
// elevators > [i] > boarding_time_s); the limit only protects the ESP's small stack from hostile input.
// A level is one container (object or array); the outermost container is level 1.
constexpr int kMaxNesting = 32;

// Python refuses to convert an integer literal of more than 4300 digits (its int/str conversion limit,
// sys.int_info.default_max_str_digits), so loads_strict refuses it; the C++ parser does the same.
constexpr size_t kMaxIntegerDigits = 4300;

// Length (2 to 4) of the well-formed UTF-8 sequence that starts at text[pos], or 0 when the bytes are not
// one (RFC 3629: no overlong form, no surrogate U+D800..U+DFFF, nothing above U+10FFFF). These are the
// rules of Python's strict UTF-8 decoder, so both languages refuse the same raw bytes (D25).
size_t utf8SequenceLength(const std::string& text, size_t pos) {
  const unsigned char lead = static_cast<unsigned char>(text[pos]);
  size_t length = 0;
  unsigned char second_low = 0x80;  // allowed range of the second byte, narrowed for some lead bytes
  unsigned char second_high = 0xBF;
  if (lead >= 0xC2 && lead <= 0xDF) {
    length = 2;
  } else if (lead >= 0xE0 && lead <= 0xEF) {
    length = 3;
    if (lead == 0xE0) second_low = 0xA0;   // overlong
    if (lead == 0xED) second_high = 0x9F;  // surrogates
  } else if (lead >= 0xF0 && lead <= 0xF4) {
    length = 4;
    if (lead == 0xF0) second_low = 0x90;   // overlong
    if (lead == 0xF4) second_high = 0x8F;  // above U+10FFFF
  } else {
    return 0;
  }
  if (pos + length > text.size()) return 0;
  for (size_t i = 1; i < length; ++i) {
    const unsigned char byte = static_cast<unsigned char>(text[pos + i]);
    const unsigned char low = i == 1 ? second_low : 0x80;
    const unsigned char high = i == 1 ? second_high : 0xBF;
    if (byte < low || byte > high) return 0;
  }
  return length;
}

class StrictParser {
 public:
  explicit StrictParser(const std::string& text) : text_(text) {}

  // Parses the whole text into root; on failure error holds Python-like "invalid JSON at line L column C".
  bool parse(JsonVariant root, std::string& error) {
    skipWhitespace();
    if (!value(root, 0)) {
      error = error_;
      return false;
    }
    skipWhitespace();
    if (pos_ < text_.size()) {
      fail("extra data after the JSON value");
      error = error_;
      return false;
    }
    return true;
  }

 private:
  // depth = number of containers around this value; a container opened here is at level depth + 1.
  bool value(JsonVariant out, int depth) {
    if (pos_ >= text_.size()) return fail("expecting a value");
    const char c = text_[pos_];
    if ((c == '{' || c == '[') && depth + 1 > kMaxNesting) return fail("nesting deeper than 32 levels");
    if (c == '{') return object(out, depth);
    if (c == '[') return array(out, depth);
    if (c == '"') {
      std::string text;
      if (!string(text)) return false;
      out.set(text);
      return true;
    }
    if (c == 't') return literal("true") && out.set(true);
    if (c == 'f') return literal("false") && out.set(false);
    if (c == 'n') return literal("null");  // the slot is already null
    if (c == '-' || (c >= '0' && c <= '9')) return number(out);
    return fail("expecting a value");  // also NaN, Infinity, single quotes...
  }

  bool object(JsonVariant out, int depth) {
    JsonObject object = out.to<JsonObject>();
    std::vector<std::string> keys;  // decoded keys seen so far, to reject duplicates (Python hook)
    ++pos_;                         // '{'
    skipWhitespace();
    if (peekIs('}')) {
      ++pos_;
      return true;
    }
    while (true) {
      skipWhitespace();
      if (!peekIs('"')) return fail("expecting a property name enclosed in double quotes");
      std::string key;
      if (!string(key)) return false;
      if (std::find(keys.begin(), keys.end(), key) != keys.end()) return fail("duplicate key '" + key + "'");
      keys.push_back(key);
      skipWhitespace();
      if (!peekIs(':')) return fail("expecting ':' delimiter");
      ++pos_;
      skipWhitespace();
      if (!value(object[key].to<JsonVariant>(), depth + 1)) return false;
      skipWhitespace();
      if (peekIs(',')) {
        ++pos_;
        continue;
      }
      if (peekIs('}')) {
        ++pos_;
        return true;
      }
      return fail("expecting ',' delimiter");
    }
  }

  bool array(JsonVariant out, int depth) {
    JsonArray array = out.to<JsonArray>();
    ++pos_;  // '['
    skipWhitespace();
    if (peekIs(']')) {
      ++pos_;
      return true;
    }
    while (true) {
      skipWhitespace();
      if (!value(array.add<JsonVariant>(), depth + 1)) return false;
      skipWhitespace();
      if (peekIs(',')) {
        ++pos_;
        continue;
      }
      if (peekIs(']')) {
        ++pos_;
        return true;
      }
      return fail("expecting ',' delimiter");
    }
  }

  // RFC 8259 string; control characters must be escaped (Python json strict=True). Raw bytes must be
  // valid UTF-8: Python decodes the input before parsing and refuses anything else (D25).
  bool string(std::string& out) {
    ++pos_;  // opening quote
    while (pos_ < text_.size()) {
      const unsigned char c = static_cast<unsigned char>(text_[pos_]);
      if (c == '"') {
        ++pos_;
        return true;
      }
      if (c < 0x20) return fail("invalid control character in a string");
      if (c >= 0x80) {
        const size_t length = utf8SequenceLength(text_, pos_);
        if (length == 0) return fail("invalid UTF-8 byte in a string");
        out.append(text_, pos_, length);
        pos_ += length;
        continue;
      }
      if (c != '\\') {
        out.push_back(static_cast<char>(c));
        ++pos_;
        continue;
      }
      ++pos_;  // backslash
      if (pos_ >= text_.size()) break;
      const char escape = text_[pos_++];
      switch (escape) {
        case '"': out.push_back('"'); break;
        case '\\': out.push_back('\\'); break;
        case '/': out.push_back('/'); break;
        case 'b': out.push_back('\b'); break;
        case 'f': out.push_back('\f'); break;
        case 'n': out.push_back('\n'); break;
        case 'r': out.push_back('\r'); break;
        case 't': out.push_back('\t'); break;
        case 'u':
          if (!unicodeEscape(out)) return false;
          break;
        default:
          return fail("invalid \\escape");
      }
    }
    return fail("unterminated string");
  }

  // \uXXXX, with surrogate pairs combined; a lone surrogate is kept as Python does (encoded as 3 bytes).
  bool unicodeEscape(std::string& out) {
    uint32_t code = 0;
    if (!hex4(code)) return false;
    if (code >= 0xD800 && code <= 0xDBFF && text_.compare(pos_, 2, "\\u") == 0) {
      const size_t saved = pos_;
      pos_ += 2;
      uint32_t low = 0;
      if (!hex4(low)) return false;
      if (low >= 0xDC00 && low <= 0xDFFF) {
        code = 0x10000 + ((code - 0xD800) << 10) + (low - 0xDC00);
      } else {
        pos_ = saved;  // not a pair: the second escape is read on its own
      }
    }
    appendUtf8(code, out);
    return true;
  }

  bool hex4(uint32_t& out) {
    if (pos_ + 4 > text_.size()) return fail("invalid \\uXXXX escape");
    out = 0;
    for (int i = 0; i < 4; ++i) {
      const char c = text_[pos_++];
      out <<= 4;
      if (c >= '0' && c <= '9') {
        out |= static_cast<uint32_t>(c - '0');
      } else if (c >= 'a' && c <= 'f') {
        out |= static_cast<uint32_t>(c - 'a' + 10);
      } else if (c >= 'A' && c <= 'F') {
        out |= static_cast<uint32_t>(c - 'A' + 10);
      } else {
        return fail("invalid \\uXXXX escape");
      }
    }
    return true;
  }

  static void appendUtf8(uint32_t code, std::string& out) {
    if (code < 0x80) {
      out.push_back(static_cast<char>(code));
    } else if (code < 0x800) {
      out.push_back(static_cast<char>(0xC0 | (code >> 6)));
      out.push_back(static_cast<char>(0x80 | (code & 0x3F)));
    } else if (code < 0x10000) {
      out.push_back(static_cast<char>(0xE0 | (code >> 12)));
      out.push_back(static_cast<char>(0x80 | ((code >> 6) & 0x3F)));
      out.push_back(static_cast<char>(0x80 | (code & 0x3F)));
    } else {
      out.push_back(static_cast<char>(0xF0 | (code >> 18)));
      out.push_back(static_cast<char>(0x80 | ((code >> 12) & 0x3F)));
      out.push_back(static_cast<char>(0x80 | ((code >> 6) & 0x3F)));
      out.push_back(static_cast<char>(0x80 | (code & 0x3F)));
    }
  }

  // JSON number grammar: -?(0|[1-9][0-9]*)(\.[0-9]+)?([eE][+-]?[0-9]+)?
  // Integers stay exact int64 values (Python int); the rest go through strtod (Python float()).
  bool number(JsonVariant out) {
    const size_t start = pos_;
    if (peekIs('-')) ++pos_;
    if (peekIs('0')) {
      ++pos_;
    } else if (!skipDigits()) {
      return fail("expecting a value");
    }
    bool is_integer = true;
    if (peekIs('.')) {
      ++pos_;
      is_integer = false;
      if (!skipDigits()) return fail("invalid number: digits expected after '.'");
    }
    if (peekIs('e') || peekIs('E')) {
      ++pos_;
      is_integer = false;
      if (peekIs('+') || peekIs('-')) ++pos_;
      if (!skipDigits()) return fail("invalid number: digits expected in the exponent");
    }
    if (pos_ < text_.size() && text_[pos_] >= '0' && text_[pos_] <= '9') {
      return fail("invalid number: leading zeros are not allowed");
    }
    const std::string token = text_.substr(start, pos_ - start);
    if (is_integer) {
      errno = 0;
      const long long integer = std::strtoll(token.c_str(), nullptr, 10);
      if (errno != ERANGE) {
        out.set(static_cast<int64_t>(integer));
        return true;
      }
      // Beyond int64: Python keeps an exact int. A double would merge neighbours (2**63 and 2**63 + 1),
      // so the exact digits are kept as raw JSON text (see isBigInteger), which also serializes unchanged.
      const size_t digits = token.size() - (token[0] == '-' ? 1 : 0);
      if (digits > kMaxIntegerDigits) return fail("invalid number: more than 4300 digits");
      return out.set(serialized(token));
    }
    const double real = std::strtod(token.c_str(), nullptr);
    if (!std::isfinite(real)) return fail("number " + token + " is too large");
    out.set(real);
    return true;
  }

  bool skipDigits() {
    const size_t start = pos_;
    while (pos_ < text_.size() && text_[pos_] >= '0' && text_[pos_] <= '9') ++pos_;
    return pos_ > start;
  }

  bool literal(const char* word) {
    const std::string expected(word);
    if (text_.compare(pos_, expected.size(), expected) != 0) return fail("expecting a value");
    pos_ += expected.size();
    return true;
  }

  void skipWhitespace() {
    // JSON whitespace only: space, tab, line feed, carriage return.
    while (pos_ < text_.size() &&
           (text_[pos_] == ' ' || text_[pos_] == '\t' || text_[pos_] == '\n' || text_[pos_] == '\r')) {
      ++pos_;
    }
  }

  bool peekIs(char c) const { return pos_ < text_.size() && text_[pos_] == c; }

  // Records the first error with its line and column (1-based, like Python's JSONDecodeError).
  bool fail(const std::string& message) {
    if (!error_.empty()) return false;
    size_t line = 1;
    size_t column = 1;
    for (size_t i = 0; i < pos_ && i < text_.size(); ++i) {
      if (text_[i] == '\n') {
        ++line;
        column = 1;
      } else {
        ++column;
      }
    }
    error_ = "invalid JSON at line " + std::to_string(line) + " column " + std::to_string(column) + ": " + message;
    return false;
  }

  const std::string& text_;
  size_t pos_ = 0;
  std::string error_;
};

// ===================================================================================== value helpers

// json.dumps(value) of the Python messages (formatting of decimals may differ slightly; paths do not).
std::string dump(JsonVariantConst value) {
  std::string text;
  serializeJson(value, text);
  return text;
}

// An integer literal beyond int64, kept by the parser as raw JSON text (its exact digits). Raw text is the
// only value of a parsed document that is none of the public ArduinoJson types.
bool isBigInteger(JsonVariantConst value) {
  return !value.isNull() && !value.is<bool>() && !value.is<double>() && !value.is<JsonString>() &&
         !value.is<JsonObjectConst>() && !value.is<JsonArrayConst>();
}

// Python is_number: a finite JSON number; true/false are never numbers (D25). The parser never stores
// NaN or infinities, so every stored number is finite; a big integer is a number, as a Python int is.
bool isNumber(JsonVariantConst value) { return (value.is<double>() && !value.is<bool>()) || isBigInteger(value); }

// Python is_integer: a number with a zero fraction (3 and 3.0 are integers, JSON Schema 2020-12).
bool isInteger(JsonVariantConst value) {
  if (!isNumber(value)) return false;
  if (value.is<long long>() || isBigInteger(value)) return true;
  const double real = value.as<double>();
  return std::floor(real) == real;
}

// Value of a number as a double (a big integer is converted from its digits, like Python's float(int)).
double numberValue(JsonVariantConst value) {
  return isBigInteger(value) ? std::strtod(dump(value).c_str(), nullptr) : value.as<double>();
}

// Integer value as int64_t; integers beyond the int64 range saturate. A saturated value is only compared
// to small minimums or rejected by the C++ range guards (it is never a floor), so saturation never changes
// a decision; exact comparisons use integerText.
int64_t integerValue(JsonVariantConst value) {
  if (value.is<long long>()) return static_cast<int64_t>(value.as<long long>());
  const double real = numberValue(value);
  if (real >= 9.2e18) return std::numeric_limits<int64_t>::max();
  if (real <= -9.2e18) return std::numeric_limits<int64_t>::min();
  return static_cast<int64_t>(real);
}

// Exact decimal digits of an integer value, as Python's str(int(value)): equal texts <=> equal integers.
// An integral double is exact, and "%.0f" prints its exact value; -0.0 is the integer 0.
std::string integerText(JsonVariantConst value) {
  if (value.is<long long>()) return std::to_string(value.as<long long>());
  if (isBigInteger(value)) return dump(value);
  const double real = value.as<double>();
  if (real == 0) return "0";
  char text[400];  // the largest double has 309 digits
  std::snprintf(text, sizeof text, "%.0f", real);
  return text;
}

// Length-aware copy of a string value: an embedded NUL ("E1\u0000x") is kept, as in a Python str.
std::string stringValue(JsonVariantConst value) {
  const JsonString text = value.as<JsonString>();
  return std::string(text.c_str(), text.size());
}

std::string keyOf(JsonPairConst pair) { return std::string(pair.key().c_str(), pair.key().size()); }

bool hasKey(JsonObjectConst object, const char* key) {
  for (JsonPairConst pair : object) {
    if (keyOf(pair) == key) return true;
  }
  return false;
}

// Python join_path: ("building", "name") -> "building.name"; top-level keys have no prefix.
std::string joinPath(const std::string& parent, const std::string& key) {
  return parent.empty() ? key : parent + "." + key;
}

std::string indexPath(const std::string& path, size_t index) { return path + "[" + std::to_string(index) + "]"; }

// Python str() of a list of ints: "[1, 2, 3]".
std::string intListText(const std::vector<int>& values) {
  std::string text = "[";
  for (size_t i = 0; i < values.size(); ++i) {
    if (i > 0) text += ", ";
    text += std::to_string(values[i]);
  }
  return text + "]";
}

bool containsSorted(const std::vector<int>& sorted, int64_t value) {
  return value >= std::numeric_limits<int>::min() && value <= std::numeric_limits<int>::max() &&
         std::binary_search(sorted.begin(), sorted.end(), static_cast<int>(value));
}

// Python BuildingConfig.servable on unbounded integers: a floor outside the int range is served by no car.
bool servable(const FleetConfig& config, int64_t src, int64_t dst) {
  for (const CarSpec& car : config.cars) {
    if (containsSorted(car.floors, src) && containsSorted(car.floors, dst)) return true;
  }
  return false;
}

// ===================================================================================== checker

// Python JsonChecker: collects every issue instead of stopping at the first one (D25). Field checks
// return false when the key is missing (already reported by object) or the value is wrong (reported).
class Checker {
 public:
  explicit Checker(std::vector<std::string>& issues) : issues_(issues) {}

  void add(const std::string& path, const std::string& message) {
    issues_.push_back((path.empty() ? std::string("(root)") : path) + ": " + message);
  }

  bool object(JsonVariantConst value, const std::string& path, std::initializer_list<const char*> required,
              std::initializer_list<const char*> optional, JsonObjectConst& out) {
    if (!value.is<JsonObjectConst>()) {
      add(path, "expected an object");
      return false;
    }
    out = value.as<JsonObjectConst>();
    for (JsonPairConst pair : out) {
      const std::string key = keyOf(pair);
      const auto matches = [&key](const char* name) { return key == name; };
      if (std::none_of(required.begin(), required.end(), matches) &&
          std::none_of(optional.begin(), optional.end(), matches)) {
        add(joinPath(path, key), "unknown key");
      }
    }
    for (const char* key : required) {
      if (!hasKey(out, key)) add(joinPath(path, key), "missing required key");
    }
    return true;
  }

  bool integer(JsonObjectConst object, const char* key, const std::string& parent, int64_t& out,
               bool has_minimum = false, int64_t minimum = 0) {
    if (!hasKey(object, key)) return false;
    const JsonVariantConst value = object[key];
    const std::string path = joinPath(parent, key);
    if (!isInteger(value)) {
      add(path, "expected an integer, got " + dump(value));
      return false;
    }
    out = integerValue(value);
    if (has_minimum && out < minimum) {
      add(path, "must be >= " + std::to_string(minimum) + ", got " + dump(value));
      return false;
    }
    return true;
  }

  enum class Bound { None, Minimum, ExclusiveMinimum };

  bool number(JsonObjectConst object, const char* key, const std::string& parent, double& out,
              Bound bound = Bound::None) {
    if (!hasKey(object, key)) return false;
    const JsonVariantConst value = object[key];
    const std::string path = joinPath(parent, key);
    if (!isNumber(value)) {
      add(path, "expected a number, got " + dump(value));
      return false;
    }
    out = numberValue(value);
    if (bound == Bound::Minimum && out < 0) {
      add(path, "must be >= 0, got " + dump(value));
      return false;
    }
    if (bound == Bound::ExclusiveMinimum && out <= 0) {
      add(path, "must be > 0, got " + dump(value));
      return false;
    }
    return true;
  }

  // A decimal input later given to to_ms: Python's number rule plus the C++ guard (kMaxDecimalInput).
  bool decimal(JsonObjectConst object, const char* key, const std::string& parent, double& out, Bound bound) {
    if (!number(object, key, parent, out, bound)) return false;
    if (out > kMaxDecimalInput) {
      add(joinPath(parent, key), "value exceeds the supported maximum of 1000000000 (C++ limit)");
      return false;
    }
    return true;
  }

  bool string(JsonObjectConst object, const char* key, const std::string& parent, std::string& out,
              bool non_empty = false) {
    if (!hasKey(object, key)) return false;
    const JsonVariantConst value = object[key];
    const std::string path = joinPath(parent, key);
    if (!value.is<JsonString>()) {
      add(path, "expected a string, got " + dump(value));
      return false;
    }
    out = stringValue(value);
    if (non_empty && out.empty()) {
      add(path, "must not be empty");
      return false;
    }
    return true;
  }

  void enumeration(JsonObjectConst object, const char* key, const std::string& parent,
                   std::initializer_list<const char*> allowed) {
    if (!hasKey(object, key)) return;
    const JsonVariantConst value = object[key];
    if (value.is<JsonString>()) {
      const std::string text = stringValue(value);
      for (const char* name : allowed) {
        if (text == name) return;
      }
    }
    std::string names;
    for (const char* name : allowed) names += (names.empty() ? "" : ", ") + std::string(name);
    add(joinPath(parent, key), "must be one of " + names + ", got " + dump(value));
  }

  // Python integer_list: an array whose items are all integers.
  bool integerList(JsonObjectConst object, const char* key, const std::string& parent, std::vector<int64_t>& out) {
    if (!hasKey(object, key)) return false;
    const JsonVariantConst value = object[key];
    const std::string path = joinPath(parent, key);
    if (!value.is<JsonArrayConst>()) {
      add(path, "expected an array of integers");
      return false;
    }
    bool valid = true;
    size_t index = 0;
    for (JsonVariantConst item : value.as<JsonArrayConst>()) {
      if (isInteger(item)) {
        out.push_back(integerValue(item));
      } else {
        add(indexPath(path, index), "expected an integer, got " + dump(item));
        valid = false;
      }
      ++index;
    }
    return valid;
  }

 private:
  std::vector<std::string>& issues_;
};

// ===================================================================================== configuration

// Python effective_capacity: min(max_persons, floor(max_weight_kg / 75)) (D18), computed in double so a
// huge max_persons cannot overflow.
double effectiveCapacity(int64_t max_persons, double max_weight_kg) {
  return std::min(static_cast<double>(max_persons), std::floor(max_weight_kg / kPassengerKg));
}

// Python ConfigValidator, method by method with the same issue order and paths.
class ConfigChecker {
 public:
  explicit ConfigChecker(std::vector<std::string>& issues) : checker_(issues) {}

  void validate(JsonVariantConst data) {
    JsonObjectConst root;
    if (!checker_.object(data, "", {"seed", "building"}, {}, root)) return;
    int64_t seed = 0;
    checker_.integer(root, "seed", "", seed);
    if (hasKey(root, "building")) checkBuilding(root["building"], "building");
  }

 private:
  void checkBuilding(JsonVariantConst value, const std::string& path) {
    JsonObjectConst building;
    if (!checker_.object(value, path, {"name", "floors", "elevators"}, {"address", "metadata"}, building)) return;
    std::string text;
    checker_.string(building, "name", path, text, true);
    checker_.string(building, "address", path, text);
    std::vector<int> floors;
    bool floors_valid = false;
    if (hasKey(building, "floors")) floors_valid = checkFloors(building["floors"], joinPath(path, "floors"), floors);
    const std::vector<int>* building_floors = floors_valid ? &floors : nullptr;
    if (hasKey(building, "metadata")) checkMetadata(building["metadata"], joinPath(path, "metadata"), building_floors);
    if (hasKey(building, "elevators")) {
      checkElevators(building["elevators"], joinPath(path, "elevators"), building_floors);
    }
  }

  void checkMetadata(JsonVariantConst value, const std::string& path, const std::vector<int>* building_floors) {
    JsonObjectConst metadata;
    if (!checker_.object(value, path, {}, {"building_type", "lobby_floor", "occupants", "timezone", "notes"},
                         metadata)) {
      return;
    }
    checker_.enumeration(metadata, "building_type", path, {"office", "residential", "hotel", "hospital", "mixed"});
    int64_t lobby = 0;
    if (checker_.integer(metadata, "lobby_floor", path, lobby) && building_floors != nullptr &&
        !containsSorted(*building_floors, lobby)) {
      checker_.add(joinPath(path, "lobby_floor"), "floor " + std::to_string(lobby) + " is not a building floor (K§13.7)");
    }
    int64_t occupants = 0;
    checker_.integer(metadata, "occupants", path, occupants, true, 0);
    std::string text;
    checker_.string(metadata, "timezone", path, text);
    checker_.string(metadata, "notes", path, text);
  }

  void checkElevators(JsonVariantConst value, const std::string& path, const std::vector<int>* building_floors) {
    if (!value.is<JsonArrayConst>()) {
      checker_.add(path, "expected an array of elevators");
      return;
    }
    const JsonArrayConst elevators = value.as<JsonArrayConst>();
    if (elevators.size() == 0) checker_.add(path, "must contain at least one elevator");
    if (elevators.size() > static_cast<size_t>(kMaxElevators)) {
      checker_.add(path, std::to_string(elevators.size()) + " elevators exceed the implementation limit of " +
                             std::to_string(kMaxElevators) + " (design C9)");
    }
    std::vector<std::string> seen;
    size_t index = 0;
    for (JsonVariantConst item : elevators) {
      const std::string item_path = indexPath(path, index++);
      std::string elevator_id;
      if (!checkElevator(item, item_path, building_floors, elevator_id)) continue;
      if (std::find(seen.begin(), seen.end(), elevator_id) != seen.end()) {
        checker_.add(joinPath(item_path, "id"), "duplicate elevator id '" + elevator_id + "' (K§13.1)");
      }
      seen.push_back(elevator_id);
    }
  }

  // Returns true (with the ID) when the ID itself is valid, for the uniqueness rule.
  bool checkElevator(JsonVariantConst value, const std::string& path, const std::vector<int>* building_floors,
                     std::string& elevator_id) {
    JsonObjectConst elevator;
    // Python ELEVATOR_KEYS, in the same order (missing keys are reported in this order).
    if (!checker_.object(value, path,
                         {"id", "floors", "initial_floor", "max_weight_kg", "max_persons", "door_open_s",
                          "door_close_s", "max_speed_floors_per_s", "acceleration_floors_per_s2", "boarding_time_s"},
                         {}, elevator)) {
      return false;
    }
    const bool id_valid = checker_.string(elevator, "id", path, elevator_id, true);

    std::vector<int> floors;
    bool floors_valid = false;
    if (hasKey(elevator, "floors")) floors_valid = checkFloors(elevator["floors"], joinPath(path, "floors"), floors);
    if (floors_valid && building_floors != nullptr) {
      std::vector<int> outside;
      for (int floor : floors) {
        if (!containsSorted(*building_floors, floor)) outside.push_back(floor);
      }
      if (!outside.empty()) {
        checker_.add(joinPath(path, "floors"), "floors " + intListText(outside) + " are not building floors (K§13.2)");
      }
    }
    int64_t initial = 0;
    if (checker_.integer(elevator, "initial_floor", path, initial) && floors_valid &&
        !containsSorted(floors, initial)) {
      checker_.add(joinPath(path, "initial_floor"),
                   "floor " + std::to_string(initial) + " is not one of the elevator's floors (K§13.3)");
    }

    double max_weight = 0;
    int64_t max_persons = 0;
    const bool weight_valid =
        checker_.number(elevator, "max_weight_kg", path, max_weight, Checker::Bound::ExclusiveMinimum);
    const bool persons_valid = checker_.integer(elevator, "max_persons", path, max_persons, true, 1);
    if (weight_valid && persons_valid && effectiveCapacity(max_persons, max_weight) < 1) {
      checker_.add(joinPath(path, "max_weight_kg"), "the car cannot carry one 75 kg passenger (D18)");
    }

    double seconds = 0;
    checker_.decimal(elevator, "door_open_s", path, seconds, Checker::Bound::Minimum);
    checker_.decimal(elevator, "door_close_s", path, seconds, Checker::Bound::Minimum);
    checkRoundedPositive(elevator, "max_speed_floors_per_s", path);
    checkRoundedPositive(elevator, "acceleration_floors_per_s2", path);
    if (hasKey(elevator, "boarding_time_s")) {
      checkBoarding(elevator["boarding_time_s"], joinPath(path, "boarding_time_s"));
    }
    return id_valid;
  }

  // D16: speed and acceleration are rounded to 1/1000; a value rounding to 0 is rejected.
  void checkRoundedPositive(JsonObjectConst object, const char* key, const std::string& parent) {
    double value = 0;
    if (checker_.decimal(object, key, parent, value, Checker::Bound::ExclusiveMinimum) && to_ms(value) < 1) {
      checker_.add(joinPath(parent, key),
                   dump(object[key]) + " rounds to 0 at 1/1000 resolution; minimum is 0.001 (D16)");
    }
  }

  void checkBoarding(JsonVariantConst value, const std::string& path) {
    JsonObjectConst boarding;
    if (!checker_.object(value, path, {"mean", "std", "min"}, {}, boarding)) return;
    double mean = 0;
    double std_dev = 0;
    double minimum = 0;
    const bool mean_valid = checker_.decimal(boarding, "mean", path, mean, Checker::Bound::ExclusiveMinimum);
    checker_.decimal(boarding, "std", path, std_dev, Checker::Bound::Minimum);
    const bool minimum_valid = checker_.decimal(boarding, "min", path, minimum, Checker::Bound::Minimum);
    if (mean_valid && minimum_valid && minimum > mean) {
      checker_.add(joinPath(path, "min"),
                   "min (" + dump(boarding["min"]) + ") must be <= mean (" + dump(boarding["mean"]) + ") (K§13.5)");
    }
  }

  // Python _check_floors: a range {"min", "max"} or a list; true (with the sorted floors) when fully valid.
  bool checkFloors(JsonVariantConst value, const std::string& path, std::vector<int>& out) {
    if (value.is<JsonObjectConst>()) return checkFloorRange(value, path, out);
    if (value.is<JsonArrayConst>()) return checkFloorList(value.as<JsonArrayConst>(), path, out);
    checker_.add(path, "expected a range {\"min\", \"max\"} or a list of floors");
    return false;
  }

  bool checkFloorRange(JsonVariantConst value, const std::string& path, std::vector<int>& out) {
    JsonObjectConst range;
    checker_.object(value, path, {"min", "max"}, {}, range);  // reports missing and extra keys
    int64_t low = 0;
    int64_t high = 0;
    const bool low_valid = checker_.integer(range, "min", path, low);
    const bool high_valid = checker_.integer(range, "max", path, high);
    if (!low_valid || !high_valid) return false;
    if (high < low) {
      checker_.add(joinPath(path, "max"), "max (" + std::to_string(high) + ") must be >= min (" +
                                              std::to_string(low) + ") (K§13.4)");
      return false;
    }
    if (!spanOk(low, high, path)) return false;
    for (int64_t floor = low; floor <= high; ++floor) out.push_back(static_cast<int>(floor));
    return true;
  }

  bool checkFloorList(JsonArrayConst list, const std::string& path, std::vector<int>& out) {
    if (list.size() == 0) {
      checker_.add(path, "must contain at least one floor");
      return false;
    }
    std::vector<int64_t> floors;
    bool valid = true;
    size_t index = 0;
    for (JsonVariantConst item : list) {
      const std::string item_path = indexPath(path, index++);
      if (!isInteger(item)) {
        checker_.add(item_path, "expected an integer, got " + dump(item));
        valid = false;
        continue;
      }
      const int64_t floor = integerValue(item);
      if (std::find(floors.begin(), floors.end(), floor) != floors.end()) {
        checker_.add(item_path, "duplicate floor " + std::to_string(floor));
        valid = false;
      } else {
        floors.push_back(floor);
      }
    }
    if (!valid) return false;
    std::sort(floors.begin(), floors.end());
    if (!spanOk(floors.front(), floors.back(), path)) return false;
    for (int64_t floor : floors) out.push_back(static_cast<int>(floor));
    return true;
  }

  // C9 span limit, checked before building the set so a huge range is never expanded.
  // Then the C++ range guard (kMaxAbsFloor), only once Python's own rules have passed, so that both
  // languages report the same paths for every input Python can handle.
  bool spanOk(int64_t low, int64_t high, const std::string& path) {
    // Computed in double: high - low in int64 could overflow for saturated values (beyond int64).
    const double span = static_cast<double>(high) - static_cast<double>(low);
    if (span > kMaxFloorSpan) {
      char text[32];
      std::snprintf(text, sizeof text, "%.0f", span);
      checker_.add(path, "floor span " + std::string(text) + " exceeds the implementation limit of " +
                             std::to_string(kMaxFloorSpan) + " (design C9)");
      return false;
    }
    if (low < -kMaxAbsFloor || high > kMaxAbsFloor) {
      checker_.add(path, "floors must be within -" + std::to_string(kMaxAbsFloor) + ".." +
                             std::to_string(kMaxAbsFloor) + " (C++ limit)");
      return false;
    }
    return true;
  }

  Checker checker_;
};

// Python FloorSet.from_wire on validated data: sorted, unique floors.
std::vector<int> floorSetFromWire(JsonVariantConst value) {
  std::vector<int> floors;
  if (value.is<JsonObjectConst>()) {
    const int low = static_cast<int>(integerValue(value["min"]));
    const int high = static_cast<int>(integerValue(value["max"]));
    for (int floor = low; floor <= high; ++floor) floors.push_back(floor);
  } else {
    for (JsonVariantConst item : value.as<JsonArrayConst>()) floors.push_back(static_cast<int>(integerValue(item)));
    std::sort(floors.begin(), floors.end());
  }
  return floors;
}

// Python ElevatorSpec.from_wire on validated data, reduced to CarSpec.
CarSpec carSpecFromWire(JsonObjectConst data) {
  CarSpec spec;
  spec.id = stringValue(data["id"]);
  spec.floors = floorSetFromWire(data["floors"]);
  spec.initial_floor = static_cast<int>(integerValue(data["initial_floor"]));
  // Clamped to int: a capacity above the number of passengers behaves like infinity anyway.
  const double capacity = effectiveCapacity(integerValue(data["max_persons"]), numberValue(data["max_weight_kg"]));
  spec.capacity = static_cast<int>(std::min(capacity, static_cast<double>(std::numeric_limits<int>::max())));
  spec.door_open_ms = to_ms(numberValue(data["door_open_s"]));
  spec.door_close_ms = to_ms(numberValue(data["door_close_s"]));
  spec.board_ms = to_ms(numberValue(data["boarding_time_s"]["mean"]));
  spec.speed_milli = to_ms(numberValue(data["max_speed_floors_per_s"]));
  spec.accel_milli = to_ms(numberValue(data["acceleration_floors_per_s2"]));
  return spec;
}

// ===================================================================================== serialization

void appendUnicodeEscape(unsigned code, std::string& out) {
  char escape[8];
  std::snprintf(escape, sizeof escape, "\\u%04x", code);
  out += escape;
}

// Makes serialized JSON valid, UTF-8 encoded JSON whatever its strings hold. ArduinoJson copies string
// bytes unchanged except for the quote, the backslash, \b \f \n \r \t and NUL, so this pass escapes:
// - the other control characters, as \u00XX (a raw control character is invalid JSON; Python escapes them);
// - a lone surrogate, which the parser keeps in its 3-byte form ED A0..BF xx as Python keeps it in a str,
//   as its \udXXX escape, which Python's json reads back as the same str (D1, equivalence);
// - any other byte that is not UTF-8, as U+FFFD (impossible after the strict parser, but an HTTP path
//   reaches the router without parsing).
// Outside strings the serializer only writes printable ASCII, so the text is scanned byte by byte
// without tracking quotes.
std::string escapeForJson(const std::string& text) {
  std::string out;
  out.reserve(text.size());
  size_t pos = 0;
  while (pos < text.size()) {
    const unsigned char c = static_cast<unsigned char>(text[pos]);
    if (c < 0x20) {
      appendUnicodeEscape(c, out);
      ++pos;
    } else if (c < 0x80) {
      out.push_back(static_cast<char>(c));
      ++pos;
    } else if (const size_t length = utf8SequenceLength(text, pos)) {
      out.append(text, pos, length);
      pos += length;
    } else if (c == 0xED && pos + 2 < text.size() && (static_cast<unsigned char>(text[pos + 1]) & 0xE0) == 0xA0 &&
               (static_cast<unsigned char>(text[pos + 2]) & 0xC0) == 0x80) {
      const unsigned code = 0xD000 | ((static_cast<unsigned char>(text[pos + 1]) & 0x3F) << 6) |
                            (static_cast<unsigned char>(text[pos + 2]) & 0x3F);
      appendUnicodeEscape(code, out);
      pos += 3;
    } else {
      out += "\\ufffd";
      ++pos;
    }
  }
  return out;
}

std::string serialize(JsonVariantConst value) {
  std::string text;
  serializeJson(value, text);
  return escapeForJson(text);
}

void writeIntList(JsonArray out, const std::vector<int>& values) {
  for (int value : values) out.add(value);
}

void writeStrings(JsonArray out, const std::vector<std::string>& values) {
  for (const std::string& value : values) out.add(value);
}

// Python CarEvaluation.to_wire: a non-eligible car has null numbers.
void writeEvaluation(JsonObject out, const CarEvaluation& evaluation) {
  out["elevator_id"] = evaluation.elevator_id;
  out["eligible"] = evaluation.eligible;
  out["capacity_ok"] = evaluation.capacity_ok;
  if (evaluation.eligible) {
    out["cost_ms"] = evaluation.cost_ms;
    out["distance"] = evaluation.distance;
    out["arrival_ms"] = evaluation.arrival_ms;
  } else {
    out["cost_ms"] = nullptr;
    out["distance"] = nullptr;
    out["arrival_ms"] = nullptr;
  }
  writeIntList(out["queue"].to<JsonArray>(), evaluation.queue);
}

// Python Decision.to_wire.
void writeDecision(JsonObject out, const Decision& decision) {
  out["request_id"] = decision.request_id;
  out["elevator_id"] = decision.elevator_id;
  out["overflow"] = decision.overflow;
  JsonArray cars = out["cars"].to<JsonArray>();
  for (const CarEvaluation& evaluation : decision.evaluations) writeEvaluation(cars.add<JsonObject>(), evaluation);
}

// Sets out[key] to value when the field applies to the phase, null otherwise (Python CarModel.snapshot).
void writeOptional(JsonObject out, const char* key, bool applies, int64_t value) {
  if (applies) {
    out[key] = value;
  } else {
    out[key] = nullptr;
  }
}

// Python CarModel.snapshot (CAR_SNAPSHOT of design 7.1).
void writeCarSnapshot(JsonObject out, const CarModel& car) {
  const ModelPhase phase = car.phase();
  out["elevator_id"] = car.elevator_id();
  out["phase"] = phaseName(phase);
  out["floor"] = car.floor();
  writeOptional(out, "t0_ms", phase == ModelPhase::IDLE || phase == ModelPhase::MOVING, car.t0_ms());
  writeOptional(out, "target", phase == ModelPhase::MOVING, car.target());
  writeOptional(out, "t_open_ms", phase == ModelPhase::OPENING || phase == ModelPhase::AT_FLOOR, car.t_open_ms());
  writeOptional(out, "exchange_end_ms", phase == ModelPhase::AT_FLOOR, car.exchange_end_ms());
  writeIntList(out["queue"].to<JsonArray>(), car.plan().queue());
  JsonArray riders = out["riders"].to<JsonArray>();
  for (const PlanPassenger& passenger : car.riders()) riders.add(passenger.pid);
  JsonArray waiting = out["waiting"].to<JsonArray>();
  for (const PlanPassenger& passenger : car.waiting()) waiting.add(passenger.pid);
  out["queue_mismatches"] = car.queue_mismatches();
  out["persons_mismatches"] = car.persons_mismatches();
}

}  // namespace

// ===================================================================================== JsonCodec

bool JsonCodec::parseDocument(const std::string& text, JsonDocument& doc, std::vector<std::string>& errors) {
  doc.clear();
  std::string error;
  if (!StrictParser(text).parse(doc.to<JsonVariant>(), error)) {
    errors.push_back(error);
    return false;
  }
  if (doc.overflowed()) {
    errors.push_back("not enough memory to parse the JSON document");
    return false;
  }
  return true;
}

bool JsonCodec::parseConfig(const std::string& text, FleetConfig& out, std::vector<std::string>& errors) {
  JsonDocument doc;
  return parseDocument(text, doc, errors) && parseConfig(doc.as<JsonVariantConst>(), out, errors);
}

bool JsonCodec::parseConfig(JsonVariantConst value, FleetConfig& out, std::vector<std::string>& errors) {
  const size_t before = errors.size();
  ConfigChecker(errors).validate(value);
  if (errors.size() != before) return false;
  const JsonObjectConst building = value["building"];
  out = FleetConfig();
  out.building_floors = floorSetFromWire(building["floors"]);
  for (JsonVariantConst elevator : building["elevators"].as<JsonArrayConst>()) {
    out.cars.push_back(carSpecFromWire(elevator.as<JsonObjectConst>()));
  }
  return true;
}

bool JsonCodec::parseRequest(const std::string& text, const FleetConfig& config, Request& out,
                             std::vector<std::string>& errors) {
  JsonDocument doc;
  return parseDocument(text, doc, errors) && parseRequest(doc.as<JsonVariantConst>(), config, out, errors);
}

bool JsonCodec::parseRequest(JsonVariantConst value, const FleetConfig& config, Request& out,
                             std::vector<std::string>& errors) {
  const size_t before = errors.size();
  Checker checker(errors);
  JsonObjectConst message;
  if (!checker.object(value, "", {"request_id", "time_s", "src", "dst"}, {}, message)) return false;
  Request request;
  double time_s = 0;
  int64_t src = 0;
  int64_t dst = 0;
  checker.string(message, "request_id", "", request.request_id, true);
  checker.decimal(message, "time_s", "", time_s, Checker::Bound::Minimum);
  const bool src_valid = checker.integer(message, "src", "", src);
  const bool dst_valid = checker.integer(message, "dst", "", dst);
  if (src_valid && dst_valid) {
    // Python MessageValidator.trip (K§13.6) on exact integers: src and dst are compared by their exact digits,
    // because two integers beyond int64 (2**63 and 2**63 + 1) saturate to the same int64_t. A servable floor
    // is a car floor, so it fits in an int.
    const std::string src_text = integerText(message["src"]);
    const std::string dst_text = integerText(message["dst"]);
    if (src_text == dst_text) {
      checker.add("src", "src and dst are both " + src_text + " (K§13.6)");
    } else if (!servable(config, src, dst)) {
      checker.add("dst", "no elevator serves both floor " + src_text + " and floor " + dst_text + " (K§13.6)");
    }
  }
  if (errors.size() != before) return false;
  request.time_ms = to_ms(time_s);
  request.src = static_cast<int>(src);
  request.dst = static_cast<int>(dst);
  out = request;
  return true;
}

bool JsonCodec::parseState(const std::string& text, const FleetConfig& config, StateMsg& out,
                           std::vector<std::string>& errors) {
  JsonDocument doc;
  return parseDocument(text, doc, errors) && parseState(doc.as<JsonVariantConst>(), config, out, errors);
}

bool JsonCodec::parseState(JsonVariantConst value, const FleetConfig& config, StateMsg& out,
                           std::vector<std::string>& errors) {
  const size_t before = errors.size();
  Checker checker(errors);
  JsonObjectConst message;
  if (!checker.object(value, "", {"elevator_id", "time_s", "floor", "queue"}, {"persons", "load_kg"}, message)) {
    return false;
  }
  StateMsg state;
  const CarSpec* spec = nullptr;
  if (checker.string(message, "elevator_id", "", state.elevator_id)) {
    const int index = config.indexOf(state.elevator_id);
    if (index < 0) {
      checker.add("elevator_id", "unknown elevator '" + state.elevator_id + "'");
    } else {
      spec = &config.cars[static_cast<size_t>(index)];
    }
  }
  double time_s = 0;
  int64_t floor = 0;
  std::vector<int64_t> queue;
  checker.decimal(message, "time_s", "", time_s, Checker::Bound::Minimum);
  if (checker.integer(message, "floor", "", floor) && !containsSorted(config.building_floors, floor)) {
    checker.add("floor", "floor " + std::to_string(floor) + " is not a building floor");
  }
  if (checker.integerList(message, "queue", "", queue) && spec != nullptr) {
    for (size_t i = 0; i < queue.size(); ++i) {
      if (!containsSorted(spec->floors, queue[i])) {
        checker.add(indexPath("queue", i),
                    "elevator '" + spec->id + "' does not stop at floor " + std::to_string(queue[i]));
      }
    }
  }
  state.has_persons = checker.integer(message, "persons", "", state.persons, true, 0);
  state.has_load = checker.number(message, "load_kg", "", state.load_kg, Checker::Bound::Minimum);
  if (errors.size() != before) return false;
  // Valid floors belong to the building or the car, so they fit in an int.
  state.time_ms = to_ms(time_s);
  state.floor = static_cast<int>(floor);
  for (int64_t stop : queue) state.queue.push_back(static_cast<int>(stop));
  out = state;
  return true;
}

std::string JsonCodec::decision(const Decision& decision) {
  JsonDocument doc;
  writeDecision(doc.to<JsonObject>(), decision);
  return serialize(doc.as<JsonVariantConst>());
}

std::string JsonCodec::snapshot(const FleetModel& fleet) {
  JsonDocument doc;
  JsonArray cars = doc.to<JsonArray>();
  for (const CarModel& car : fleet.cars()) writeCarSnapshot(cars.add<JsonObject>(), car);
  return serialize(doc.as<JsonVariantConst>());
}

std::string JsonCodec::tables(const FleetModel& fleet) {
  JsonDocument doc;
  JsonArray cars = doc.to<JsonArray>();
  for (const CarModel& car : fleet.cars()) {
    JsonObject entry = cars.add<JsonObject>();
    entry["elevator_id"] = car.elevator_id();
    JsonArray travel = entry["travel_ms"].to<JsonArray>();
    for (int64_t value : car.table().travelTable()) travel.add(value);
    JsonArray brake = entry["brake_ms"].to<JsonArray>();
    for (int64_t value : car.table().brakeTable()) brake.add(value);
  }
  return serialize(doc.as<JsonVariantConst>());
}

std::string JsonCodec::plan(const Plan& plan) {
  JsonDocument doc;
  JsonArray stops = doc.to<JsonArray>();
  for (const PlannedStop& stop : plan.stops) {
    JsonObject entry = stops.add<JsonObject>();
    entry["floor"] = stop.floor;
    writeStrings(entry["exits"].to<JsonArray>(), stop.exits);
    writeStrings(entry["boards"].to<JsonArray>(), stop.boards);
  }
  return serialize(doc.as<JsonVariantConst>());
}

std::string JsonCodec::status(const Status& status) {
  JsonDocument doc;
  JsonObject out = doc.to<JsonObject>();
  out["configured"] = status.configured;
  out["method"] = methodName(status.method);
  out["requests"] = status.requests;
  out["duplicates"] = status.duplicates;
  out["states"] = status.states;
  out["errors"] = status.errors;
  out["queue_mismatches"] = status.queue_mismatches;
  out["persons_mismatches"] = status.persons_mismatches;
  if (status.has_last_decision) {
    writeDecision(out["last_decision"].to<JsonObject>(), status.last_decision);
  } else {
    out["last_decision"] = nullptr;
  }
  return serialize(doc.as<JsonVariantConst>());
}

std::string JsonCodec::response(const std::string& request_id, const std::string& elevator_id) {
  JsonDocument doc;
  doc["request_id"] = request_id;
  doc["elevator_id"] = elevator_id;
  return serialize(doc.as<JsonVariantConst>());
}

std::string JsonCodec::errors(const std::vector<std::string>& errors) {
  JsonDocument doc;
  doc["ok"] = false;
  writeStrings(doc["errors"].to<JsonArray>(), errors);
  return serialize(doc.as<JsonVariantConst>());
}

std::string JsonCodec::error(const std::string& error) {
  JsonDocument doc;
  doc["ok"] = false;
  doc["error"] = error;
  return serialize(doc.as<JsonVariantConst>());
}

std::string JsonCodec::toJson(const JsonDocument& doc) { return serialize(doc.as<JsonVariantConst>()); }

bool JsonCodec::readString(JsonVariantConst value, std::string& out) {
  if (!value.is<JsonString>()) return false;
  out = stringValue(value);
  return true;
}

}  // namespace elevator
