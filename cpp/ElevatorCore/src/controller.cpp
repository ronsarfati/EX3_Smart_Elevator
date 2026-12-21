// Controller of design 5.9 (no Python equivalent: on the PC the simulator plays this role).
#include "controller.h"

namespace elevator {

bool Controller::configure(const FleetConfig& config, Method method, std::string& error) {
  if (config.cars.empty()) {
    error = "the configuration has no elevator";
    return false;
  }
  allocator_ = makeAllocator(method, config);
  method_ = method;
  has_last_time_ = false;
  last_time_ms_ = 0;
  answered_.clear();
  requests_ = 0;
  duplicates_ = 0;
  states_ = 0;
  errors_ = 0;
  has_last_decision_ = false;
  last_decision_ = Decision();
  return true;
}

bool Controller::onState(const StateMsg& state, bool& duplicate, std::string& error) {
  duplicate = false;
  if (!requireConfigured(error)) {
    ++errors_;
    return false;
  }
  // An exact repeat of the car's last report is a duplicate, ignored as in Python CarModel.apply_state,
  // before the time-order rule: a resent report is not "older than the last message" (other messages may
  // have arrived in between) and must not be counted as an error. It changes neither the model nor the clock.
  const CarModel* car = allocator_->fleet().car(state.elevator_id);
  if (car != nullptr && car->isDuplicate(state)) {
    duplicate = true;
    ++states_;
    return true;
  }
  if (!checkTime(state.time_ms, error)) {
    ++errors_;
    return false;
  }
  if (!allocator_->onState(state, error)) {
    ++errors_;
    return false;
  }
  ++states_;
  has_last_time_ = true;
  last_time_ms_ = state.time_ms;
  return true;
}

bool Controller::choose(const Request& request, Decision& out, std::string& error) const {
  return requireConfigured(error) && allocator_->choose(request, out, error);
}

bool Controller::commit(const Request& request, const std::string& elevator_id, std::string& error) {
  return requireConfigured(error) && allocator_->commit(request, elevator_id, error);
}

int Controller::handleRequest(const Request& request, const std::string& canonical_body, std::string& elevator_id,
                              std::string& error) {
  if (!requireConfigured(error)) {
    ++errors_;
    return kNotConfigured;
  }
  const auto previous = answered_.find(request.request_id);
  if (previous != answered_.end()) {
    if (previous->second.first != canonical_body) {
      ++errors_;
      error = "request_id '" + request.request_id + "' was already used with another body";
      return kBadRequest;
    }
    // Same message sent again (e.g. a client retry after a timeout): same answer, no second commit.
    ++duplicates_;
    elevator_id = previous->second.second;
    return kOk;
  }
  Decision decision;
  if (!checkTime(request.time_ms, error) || !allocator_->choose(request, decision, error) ||
      !allocator_->commit(request, decision.elevator_id, error)) {
    ++errors_;
    return kBadRequest;
  }
  answered_[request.request_id] = std::make_pair(canonical_body, decision.elevator_id);
  ++requests_;
  has_last_time_ = true;
  last_time_ms_ = request.time_ms;
  last_decision_ = decision;
  has_last_decision_ = true;
  elevator_id = decision.elevator_id;
  return kOk;
}

Status Controller::status() const {
  Status status;
  status.configured = isConfigured();
  status.method = method_;
  status.requests = requests_;
  status.duplicates = duplicates_;
  status.states = states_;
  status.errors = errors_;
  if (isConfigured()) {
    status.queue_mismatches = allocator_->fleet().queueMismatches();
    status.persons_mismatches = allocator_->fleet().personsMismatches();
  }
  status.has_last_decision = has_last_decision_;
  status.last_decision = last_decision_;
  return status;
}

bool Controller::requireConfigured(std::string& error) const {
  if (isConfigured()) return true;
  error = "not configured: send the configuration first";
  return false;
}

bool Controller::checkTime(int64_t time_ms, std::string& error) const {
  if (!has_last_time_ || time_ms >= last_time_ms_) return true;
  error = "message time " + std::to_string(time_ms) + " ms is earlier than the last message (" +
          std::to_string(last_time_ms_) + " ms)";
  return false;
}

}  // namespace elevator
