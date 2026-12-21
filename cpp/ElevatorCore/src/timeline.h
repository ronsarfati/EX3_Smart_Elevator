// Estimated times of a plan: when the doors open at each stop (design 2.6, annexes B and C).
// Python: elevator/core/timeline.py TimelineEstimator.
#pragma once

#include <cstdint>

#include "types.h"

namespace elevator {

class CarModel;  // car_model.h includes this header, so only a declaration here (as Python's TYPE_CHECKING)

class TimelineEstimator {
 public:
  // Doors-open time of every stop of plan for car as believed at now_ms. Arrival of a passenger = doors
  // fully open at their dst; every entry and exit takes the car's mean boarding time (D20).
  static Timeline estimate(const CarModel& car, const Plan& plan, int64_t now_ms);
};

}  // namespace elevator
