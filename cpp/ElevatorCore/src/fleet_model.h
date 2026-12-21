// All car models of a building, the global assignment counter and the routing of state reports.
// Python: elevator/core/fleet.py FleetModel.
#pragma once

#include <cstddef>
#include <cstdint>
#include <string>
#include <vector>

#include "car_model.h"
#include "types.h"

namespace elevator {

class FleetModel {
 public:
  // One CarModel per elevator, in configuration order (the tie-breaker everywhere, D16, D22).
  explicit FleetModel(const FleetConfig& config);

  const FleetConfig& config() const { return config_; }
  const std::vector<CarModel>& cars() const { return cars_; }
  // The model of one car, or nullptr for an unknown ID (Python raises UnknownElevatorError).
  const CarModel* car(const std::string& elevator_id) const;

  // One evaluation per car, in configuration order (design 2.7). Changes nothing.
  std::vector<CarEvaluation> evaluate(const Request& request) const;
  // Capacity filter of D17: indexes (into evaluations) of eligible cars whose plan never exceeds
  // capacity; if there is none, every eligible car with overflow = true. Returns false when no car
  // serves the trip (Python NoEligibleCarError).
  bool candidates(const std::vector<CarEvaluation>& evaluations, std::vector<size_t>& out, bool& overflow) const;
  // Commits request to a car (final, R56). The car must exist and serve both floors (R71).
  bool assign(const Request& request, const std::string& elevator_id, std::string& error);
  // Routes a state report to its car; false for an unknown ID.
  bool applyState(const StateMsg& state, std::string& error);

  // Mismatch counters summed over the cars (Python stats(), D15).
  int64_t queueMismatches() const;
  int64_t personsMismatches() const;

 private:
  FleetConfig config_;
  std::vector<CarModel> cars_;
  // Global assignment order of passengers, shared by all cars (seq of the planner).
  int64_t next_seq_;
};

}  // namespace elevator
