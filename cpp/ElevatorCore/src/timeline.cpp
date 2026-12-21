// Python: elevator/core/timeline.py (rules of design 2.6), reading the car model's read-only getters.
#include "timeline.h"

#include <algorithm>
#include <cstdlib>

#include "car_model.h"

namespace elevator {

Timeline TimelineEstimator::estimate(const CarModel& car, const Plan& plan, int64_t now_ms) {
  const CarSpec& spec = car.spec();
  const MotionTable& table = car.table();
  const int64_t board_ms = spec.board_ms;
  int64_t load = static_cast<int64_t>(car.riders().size());
  Timeline timeline;
  timeline.capacity_ok = load <= spec.capacity;
  if (plan.isEmpty()) return timeline;

  const int first_floor = plan.stops[0].floor;
  // The start gives either the doors-open time of the first stop (first_open) or a departure time
  // (departure) from floor position; exactly one of the two is set (Python: first_open is None or not).
  bool has_first_open = false;
  int64_t first_open = 0;
  int64_t departure = 0;
  int position = car.floor();
  switch (car.phase()) {
    case ModelPhase::IDLE:
      if (first_floor == car.floor()) {
        has_first_open = true;
        first_open = now_ms + spec.door_open_ms;
      } else {
        departure = now_ms;
      }
      break;
    case ModelPhase::OPENING:
      if (first_floor == car.floor()) {
        has_first_open = true;
        first_open = std::max(car.t_open_ms(), now_ms);
      } else {
        departure = std::max(car.t_open_ms() + spec.door_close_ms, now_ms);
      }
      break;
    case ModelPhase::AT_FLOOR:
      if (first_floor == car.floor()) {
        // Doors assumed closing at the end of the exchange, then reopening (D21).
        has_first_open = true;
        first_open = std::max(now_ms, car.exchange_end_ms()) + spec.door_open_ms;
      } else {
        // Annex B: never assume a departure that should already have been reported.
        departure = std::max(car.exchange_end_ms() + spec.door_close_ms, now_ms);
      }
      break;
    case ModelPhase::MOVING:  // from car.floor() toward car.target(), left at t0_ms
      has_first_open = true;
      first_open = std::max(car.t0_ms() + table.travel_ms(std::abs(first_floor - car.floor())) + spec.door_open_ms,
                            now_ms);
      break;
  }

  for (size_t index = 0; index < plan.stops.size(); ++index) {
    const PlannedStop& stop = plan.stops[index];
    int64_t doors_open = 0;
    if (index == 0 && has_first_open) {
      doors_open = first_open;
    } else {
      doors_open = departure + table.travel_ms(std::abs(stop.floor - position)) + spec.door_open_ms;
    }
    for (const std::string& pid : stop.exits) timeline.dropoff_ms.emplace_back(pid, doors_open);
    for (const std::string& pid : stop.boards) timeline.pickup_ms.emplace_back(pid, doors_open);
    timeline.stop_open_ms.push_back(doors_open);
    load += static_cast<int64_t>(stop.boards.size()) - static_cast<int64_t>(stop.exits.size());
    if (load > spec.capacity) timeline.capacity_ok = false;
    const int64_t movements = static_cast<int64_t>(stop.exits.size() + stop.boards.size());
    departure = doors_open + movements * board_ms + spec.door_close_ms;
    position = stop.floor;
  }
  return timeline;
}

}  // namespace elevator
