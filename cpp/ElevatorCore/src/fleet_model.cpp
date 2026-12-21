// Python: elevator/core/fleet.py.
#include "fleet_model.h"

#include <memory>

namespace elevator {

FleetModel::FleetModel(const FleetConfig& config) : config_(config), next_seq_(0) {
  cars_.reserve(config_.cars.size());
  for (const CarSpec& spec : config_.cars) {
    auto shared_spec = std::make_shared<const CarSpec>(spec);
    auto table = std::make_shared<const MotionTable>(spec.speed_milli, spec.accel_milli, spec.span());
    cars_.emplace_back(shared_spec, table);
  }
}

const CarModel* FleetModel::car(const std::string& elevator_id) const {
  const int index = config_.indexOf(elevator_id);
  return index < 0 ? nullptr : &cars_[static_cast<size_t>(index)];
}

std::vector<CarEvaluation> FleetModel::evaluate(const Request& request) const {
  std::vector<CarEvaluation> evaluations;
  evaluations.reserve(cars_.size());
  for (const CarModel& car : cars_) evaluations.push_back(car.evaluate(request, next_seq_));
  return evaluations;
}

bool FleetModel::candidates(const std::vector<CarEvaluation>& evaluations, std::vector<size_t>& out,
                            bool& overflow) const {
  std::vector<size_t> eligible;
  for (size_t index = 0; index < evaluations.size(); ++index) {
    if (evaluations[index].eligible) eligible.push_back(index);
  }
  if (eligible.empty()) return false;  // no elevator serves both floors of this request
  std::vector<size_t> with_room;
  for (size_t index : eligible) {
    if (evaluations[index].capacity_ok) with_room.push_back(index);
  }
  if (!with_room.empty()) {
    out = with_room;
    overflow = false;
  } else {
    out = eligible;
    overflow = true;
  }
  return true;
}

bool FleetModel::assign(const Request& request, const std::string& elevator_id, std::string& error) {
  const int index = config_.indexOf(elevator_id);
  if (index < 0) {
    error = "unknown elevator '" + elevator_id + "'";
    return false;
  }
  CarModel& car = cars_[static_cast<size_t>(index)];
  if (!car.spec().serves(request.src, request.dst)) {
    error = "elevator '" + elevator_id + "' does not serve floors " + std::to_string(request.src) + " and " +
            std::to_string(request.dst) + " (request " + request.request_id + ")";
    return false;
  }
  car.assign(request, next_seq_);
  ++next_seq_;
  return true;
}

bool FleetModel::applyState(const StateMsg& state, std::string& error) {
  const int index = config_.indexOf(state.elevator_id);
  if (index < 0) {
    error = "unknown elevator '" + state.elevator_id + "'";
    return false;
  }
  cars_[static_cast<size_t>(index)].applyState(state);
  return true;
}

int64_t FleetModel::queueMismatches() const {
  int64_t total = 0;
  for (const CarModel& car : cars_) total += car.queue_mismatches();
  return total;
}

int64_t FleetModel::personsMismatches() const {
  int64_t total = 0;
  for (const CarModel& car : cars_) total += car.persons_mismatches();
  return total;
}

}  // namespace elevator
