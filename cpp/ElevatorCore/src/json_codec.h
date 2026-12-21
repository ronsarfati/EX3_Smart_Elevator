// The only part of the core that knows JSON (design 5.9): strict parsing, validation with the rules of
// Python's elevator/files (strict_json.py, config_validator.py, message_validator.py, D25), and
// serialization of the design 7.1 / 7.2 objects. The algorithm files never include ArduinoJson.
//
// Error strings have the Python form "<path>: <message>" (ValidationIssue.__str__), with the same paths
// as the Python validators, so the equivalence tests can compare the two lists of rejected fields.
#pragma once

// Same number model on the PC and on the ESP32: doubles and 64-bit integers (D16 needs both).
#ifndef ARDUINOJSON_USE_DOUBLE
#define ARDUINOJSON_USE_DOUBLE 1
#endif
#ifndef ARDUINOJSON_USE_LONG_LONG
#define ARDUINOJSON_USE_LONG_LONG 1
#endif
#include <ArduinoJson.h>

#if ARDUINOJSON_USE_DOUBLE != 1 || ARDUINOJSON_USE_LONG_LONG != 1
#error "ElevatorCore needs ARDUINOJSON_USE_DOUBLE=1 and ARDUINOJSON_USE_LONG_LONG=1 (include ElevatorCore.h first)"
#endif

#include <cstddef>
#include <string>
#include <vector>

#include "controller.h"
#include "fleet_model.h"
#include "types.h"

namespace elevator {

class JsonCodec {
 public:
  // Largest accepted HTTP body (design 5.9); checked by the HTTP router.
  static constexpr size_t kMaxBodyBytes = 8192;

  // Strict parse (Python loads_strict): RFC 8259 syntax only (no single quotes, no unquoted keys, no
  // comments, no leading zeros, no trailing data), no duplicate key, no NaN/Infinity, no number too large
  // for a double. Decimal numbers are converted with strtod (correctly rounded, like Python's float()).
  static bool parseDocument(const std::string& text, JsonDocument& doc, std::vector<std::string>& errors);

  // SimulationConfig (Python ConfigValidator.validate then BuildingConfig.from_wire).
  static bool parseConfig(const std::string& text, FleetConfig& out, std::vector<std::string>& errors);
  static bool parseConfig(JsonVariantConst value, FleetConfig& out, std::vector<std::string>& errors);
  // Request (Python MessageValidator.request, including the K§13.6 trip rule, then Request.from_wire).
  static bool parseRequest(const std::string& text, const FleetConfig& config, Request& out,
                           std::vector<std::string>& errors);
  static bool parseRequest(JsonVariantConst value, const FleetConfig& config, Request& out,
                           std::vector<std::string>& errors);
  // ElevatorState (Python MessageValidator.state, then ElevatorState.from_wire).
  static bool parseState(const std::string& text, const FleetConfig& config, StateMsg& out,
                         std::vector<std::string>& errors);
  static bool parseState(JsonVariantConst value, const FleetConfig& config, StateMsg& out,
                         std::vector<std::string>& errors);

  // DECISION of design 7.1 (Python Decision.to_wire).
  static std::string decision(const Decision& decision);
  // [CAR_SNAPSHOT, ...] (Python FleetModel.snapshot).
  static std::string snapshot(const FleetModel& fleet);
  // [{"elevator_id", "travel_ms", "brake_ms"}, ...] (Python FleetModel.tables).
  static std::string tables(const FleetModel& fleet);
  // [{"floor", "exits", "boards"}, ...] of a plan (alloc_cli "plan" command, planner equivalence).
  static std::string plan(const Plan& plan);
  // GET /status body (design 7.2).
  static std::string status(const Status& status);
  // The contract Response: exactly {"request_id", "elevator_id"} (K§10).
  static std::string response(const std::string& request_id, const std::string& elevator_id);
  // {"ok":false,"errors":[...]} and {"ok":false,"error":"..."}.
  static std::string errors(const std::vector<std::string>& errors);
  static std::string error(const std::string& error);

  // Any document as JSON text that is always valid UTF-8 JSON: control characters, lone surrogates and
  // stray bytes inside strings are escaped (ArduinoJson alone writes them raw). Every reply goes through it.
  static std::string toJson(const JsonDocument& doc);
  // A string value read with its length (an embedded NUL is kept, as in a Python str); false if not a string.
  static bool readString(JsonVariantConst value, std::string& out);
};

}  // namespace elevator
