// Application state of the ESP (design 5.9): configuration, allocator, idempotency map, counters and
// last decision. Shared by the firmware, the fake ESP and alloc_cli; it contains no JSON and no Arduino code.
#pragma once

#include <cstdint>
#include <map>
#include <memory>
#include <string>
#include <utility>

#include "allocators.h"
#include "fleet_model.h"
#include "types.h"

namespace elevator {

// Counters reported by GET /status (design 7.2).
struct Status {
  bool configured = false;
  Method method = Method::Cost;
  int64_t requests = 0;    // requests committed (duplicates not counted)
  int64_t duplicates = 0;  // repeated request_id with an identical body (answered again, not committed)
  int64_t states = 0;      // state reports accepted
  int64_t errors = 0;      // rejected messages
  int64_t queue_mismatches = 0;
  int64_t persons_mismatches = 0;
  bool has_last_decision = false;
  Decision last_decision;
};

class Controller {
 public:
  // HTTP status codes returned by handleRequest (design 7.2).
  static constexpr int kOk = 200;
  static constexpr int kBadRequest = 400;
  static constexpr int kNotConfigured = 409;

  // Full reset: new allocator, empty idempotency map, counters at zero.
  bool configure(const FleetConfig& config, Method method, std::string& error);
  bool isConfigured() const { return allocator_ != nullptr; }
  // Valid only when isConfigured().
  const FleetConfig& config() const { return allocator_->fleet().config(); }
  const FleetModel& fleet() const { return allocator_->fleet(); }

  // Applies a validated state report; duplicate = exact copy of this car's last report (ignored by the
  // model, accepted even if older than the last message). Rejected when not configured, for an unknown
  // car, or older than the last message.
  bool onState(const StateMsg& state, bool& duplicate, std::string& error);
  // Equivalence entry points (alloc_cli choose/commit): plain allocator calls, no idempotency.
  bool choose(const Request& request, Decision& out, std::string& error) const;
  bool commit(const Request& request, const std::string& elevator_id, std::string& error);
  // POST /request: idempotent choose + commit. canonical_body identifies the message for repeated IDs.
  // Returns kOk (elevator_id set), kBadRequest or kNotConfigured (error set).
  int handleRequest(const Request& request, const std::string& canonical_body, std::string& elevator_id,
                    std::string& error);
  // Counts a message rejected before it reached the controller (e.g. invalid JSON).
  void countError() { ++errors_; }
  Status status() const;

 private:
  bool requireConfigured(std::string& error) const;
  // Messages must arrive in time order: a message older than the last accepted one is rejected.
  bool checkTime(int64_t time_ms, std::string& error) const;

  std::unique_ptr<FleetAllocator> allocator_;
  Method method_ = Method::Cost;
  bool has_last_time_ = false;
  int64_t last_time_ms_ = 0;
  // request_id -> (canonical body, chosen elevator): the answer to repeat for a duplicate request.
  std::map<std::string, std::pair<std::string, std::string>> answered_;
  int64_t requests_ = 0;
  int64_t duplicates_ = 0;
  int64_t states_ = 0;
  int64_t errors_ = 0;
  bool has_last_decision_ = false;
  Decision last_decision_;
};

}  // namespace elevator
