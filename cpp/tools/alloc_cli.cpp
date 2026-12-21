// alloc_cli: the C++ allocation core behind a JSON-lines protocol on stdin/stdout (design 7.1, D1, D29).
//
// One JSON object per input line, exactly one JSON object per output line, flushed at once, so the
// Python side (elevator/remote/cpp_process.py) can drive it like a function call. Commands:
// config, state, choose, commit, snapshot, tables, plan, http, quit. "http" passes one HTTP request to the
// same HttpRouter as the firmware, which is how the fake ESP serves the ESP API on the PC (D29). Errors never stop the loop: they are
// answered with {"ok":false,"error":"..."} or, for validation, {"ok":false,"errors":[...]} (D25).
#include <initializer_list>
#include <iostream>
#include <string>
#include <vector>

#include "ElevatorCore.h"

namespace {

using elevator::Anchor;
using elevator::Controller;
using elevator::Decision;
using elevator::FleetConfig;
using elevator::HttpReply;
using elevator::HttpRouter;
using elevator::JsonCodec;
using elevator::Method;
using elevator::Plan;
using elevator::PlanPassenger;
using elevator::Request;
using elevator::StateMsg;
using elevator::StopPlanner;

const char kOk[] = "{\"ok\":true}";

// An integer of the plan command: true/false are not integers (D25), and a
// non-integral or out-of-range number is refused instead of being truncated by as<int>().
bool isStrictInt(JsonVariantConst value) { return value.is<int>() && !value.is<bool>(); }

// Executes one command line and returns the reply line; sets quit for the "quit" command.
class CommandHandler {
 public:
  std::string handle(const std::string& line, bool& quit) {
    JsonDocument doc;
    std::vector<std::string> errors;
    if (!JsonCodec::parseDocument(line, doc, errors)) return JsonCodec::errors(errors);
    const JsonObjectConst command = doc.as<JsonObjectConst>();
    std::string name;  // read with its length: "snapshot\u0000x" is not "snapshot"
    if (command.isNull() || !JsonCodec::readString(command["cmd"], name)) {
      return JsonCodec::error("expected an object with a string \"cmd\"");
    }
    if (name == "config") return checkedKeys(command, {"cmd", "method", "config"}) ? config(command) : keyError_;
    if (name == "state") return checkedKeys(command, {"cmd", "state"}) ? state(command) : keyError_;
    if (name == "choose") return checkedKeys(command, {"cmd", "request"}) ? choose(command) : keyError_;
    if (name == "commit") return checkedKeys(command, {"cmd", "request", "elevator_id"}) ? commit(command) : keyError_;
    if (name == "snapshot") return checkedKeys(command, {"cmd"}) ? snapshot() : keyError_;
    if (name == "tables") return checkedKeys(command, {"cmd"}) ? tables() : keyError_;
    if (name == "plan") return checkedKeys(command, {"cmd", "anchor", "riders", "waiting"}) ? plan(command) : keyError_;
    if (name == "http") return checkedKeys(command, {"cmd", "method", "path", "query", "body"}) ? http(command) : keyError_;
    if (name == "quit") {
      quit = true;
      return std::string();  // no reply: the process ends
    }
    return JsonCodec::error("unknown command '" + name + "'");
  }

 private:
  // Every listed key must be present and no other key is allowed (catches typos in the Python driver).
  bool checkedKeys(JsonObjectConst command, std::initializer_list<const char*> keys) {
    for (const char* key : keys) {
      if (command[key].isUnbound()) {
        keyError_ = JsonCodec::error(std::string("missing key '") + key + "'");
        return false;
      }
    }
    for (JsonPairConst pair : command) {
      const std::string key(pair.key().c_str(), pair.key().size());
      bool known = false;
      for (const char* allowed : keys) known = known || key == allowed;
      if (!known) {
        keyError_ = JsonCodec::error("unknown key '" + key + "'");
        return false;
      }
    }
    return true;
  }

  std::string config(JsonObjectConst command) {
    Method method = Method::Cost;
    std::string method_name;
    if (!JsonCodec::readString(command["method"], method_name) || !elevator::parseMethod(method_name, method)) {
      return JsonCodec::error("method must be one of cost, round_robin, nearest");
    }
    FleetConfig fleet_config;
    std::vector<std::string> errors;
    if (!JsonCodec::parseConfig(command["config"], fleet_config, errors)) return JsonCodec::errors(errors);
    std::string error;
    if (!controller_.configure(fleet_config, method, error)) return JsonCodec::error(error);
    return kOk;
  }

  std::string state(JsonObjectConst command) {
    if (!controller_.isConfigured()) return notConfigured();
    StateMsg message;
    std::vector<std::string> errors;
    if (!JsonCodec::parseState(command["state"], controller_.config(), message, errors)) {
      return JsonCodec::errors(errors);
    }
    bool duplicate = false;
    std::string error;
    if (!controller_.onState(message, duplicate, error)) return JsonCodec::error(error);
    return duplicate ? "{\"ok\":true,\"duplicate\":true}" : "{\"ok\":true,\"duplicate\":false}";
  }

  std::string choose(JsonObjectConst command) {
    Request request;
    std::string reply;
    if (!readRequest(command, request, reply)) return reply;
    Decision decision;
    std::string error;
    if (!controller_.choose(request, decision, error)) return JsonCodec::error(error);
    return "{\"ok\":true,\"decision\":" + JsonCodec::decision(decision) + "}";
  }

  std::string commit(JsonObjectConst command) {
    Request request;
    std::string reply;
    if (!readRequest(command, request, reply)) return reply;
    std::string elevator_id;  // "E1\u0000x" is an unknown car, as in Python
    if (!JsonCodec::readString(command["elevator_id"], elevator_id)) {
      return JsonCodec::error("elevator_id must be a string");
    }
    std::string error;
    if (!controller_.commit(request, elevator_id, error)) return JsonCodec::error(error);
    return kOk;
  }

  std::string snapshot() {
    if (!controller_.isConfigured()) return notConfigured();
    return "{\"ok\":true,\"cars\":" + JsonCodec::snapshot(controller_.fleet()) + "}";
  }

  std::string tables() {
    if (!controller_.isConfigured()) return notConfigured();
    return "{\"ok\":true,\"cars\":" + JsonCodec::tables(controller_.fleet()) + "}";
  }

  // Planner unit equivalence: no configuration needed, only an anchor and two passenger lists.
  std::string plan(JsonObjectConst command) {
    const JsonObjectConst anchor_json = command["anchor"];
    const JsonVariantConst direction = anchor_json["direction"];
    if (!isStrictInt(anchor_json["floor"]) || !anchor_json["stopped"].is<bool>() || !isStrictInt(direction) ||
        (direction.as<int>() != 1 && direction.as<int>() != -1)) {
      return JsonCodec::error("anchor must be {\"floor\": int, \"direction\": 1 or -1, \"stopped\": bool}");
    }
    const Anchor anchor{anchor_json["floor"].as<int>(), direction.as<int>(), anchor_json["stopped"].as<bool>()};
    std::vector<PlanPassenger> riders;
    std::vector<PlanPassenger> waiting;
    std::string error;
    if (!readPassengers(command["riders"], riders, error) || !readPassengers(command["waiting"], waiting, error)) {
      return JsonCodec::error(error);
    }
    Plan result;
    if (!StopPlanner::plan(anchor, riders, waiting, result)) {
      return JsonCodec::error("passengers left after three passes of the stop planner");
    }
    return "{\"ok\":true,\"stops\":" + JsonCodec::plan(result) + "}";
  }

  // One HTTP request for the fake ESP (design 7.1): the router's reply is returned as text in "body", so
  // the Python server sends exactly the bytes the firmware would send.
  std::string http(JsonObjectConst command) {
    // Read with their lengths, so a NUL inside a path or body reaches the router as the firmware would see it.
    std::string parts[4];
    const char* const keys[4] = {"method", "path", "query", "body"};
    for (size_t i = 0; i < 4; ++i) {
      if (!JsonCodec::readString(command[keys[i]], parts[i])) {
        return JsonCodec::error(std::string(keys[i]) + " must be a string");
      }
    }
    const HttpReply reply = router_.route(parts[0], parts[1], parts[2], parts[3]);
    JsonDocument doc;
    doc["ok"] = true;
    doc["status"] = reply.status;
    doc["body"] = reply.body;
    return JsonCodec::toJson(doc);
  }

  static bool readPassengers(JsonVariantConst value, std::vector<PlanPassenger>& out, std::string& error) {
    if (!value.is<JsonArrayConst>()) {
      error = "riders and waiting must be arrays";
      return false;
    }
    for (JsonVariantConst item : value.as<JsonArrayConst>()) {
      std::string pid;
      if (!JsonCodec::readString(item["pid"], pid) || !isStrictInt(item["src"]) || !isStrictInt(item["dst"]) ||
          !item["seq"].is<long long>() || item["seq"].is<bool>() || item["src"].as<int>() == item["dst"].as<int>()) {
        error = "each passenger must be {\"pid\": str, \"src\": int, \"dst\": int (!= src), \"seq\": int}";
        return false;
      }
      out.push_back(PlanPassenger{pid, item["src"].as<int>(), item["dst"].as<int>(),
                                  static_cast<int64_t>(item["seq"].as<long long>())});
    }
    return true;
  }

  // Validates the "request" field against the configuration (K§9, K§13.6); reply is set on failure.
  bool readRequest(JsonObjectConst command, Request& out, std::string& reply) {
    if (!controller_.isConfigured()) {
      reply = notConfigured();
      return false;
    }
    std::vector<std::string> errors;
    if (!JsonCodec::parseRequest(command["request"], controller_.config(), out, errors)) {
      reply = JsonCodec::errors(errors);
      return false;
    }
    return true;
  }

  static std::string notConfigured() { return JsonCodec::error("not configured: send the config command first"); }

  Controller controller_;
  // Routes HTTP requests to the same controller as the other commands (one application state per process).
  HttpRouter router_{controller_};
  std::string keyError_;
};

}  // namespace

int main() {
  CommandHandler handler;
  std::string line;
  while (std::getline(std::cin, line)) {
    bool quit = false;
    const std::string reply = handler.handle(line, quit);
    if (quit) return 0;  // design 7.1: "quit" ends the process with exit code 0, without a reply
    std::cout << reply << '\n' << std::flush;
  }
  return 0;  // end of input (the Python side closed the pipe)
}
