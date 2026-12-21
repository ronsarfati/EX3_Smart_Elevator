// Python: elevator/core/motion.py. The doubles are computed with the same operations, in the same
// order, then rounded once to integer milliseconds (D16). Built with -ffp-contract=off so the compiler
// never fuses a multiply and an add into one FMA instruction, which would round differently.
#include "motion.h"

#include <cmath>

#include "types.h"

namespace elevator {

namespace {

// Python MotionTable._times: travel and brake-start times in seconds for k floors.
void times(int k, double v, double a, double vv_a, double& travel_s, double& brake_s) {
  if (k == 0) {
    travel_s = 0.0;
    brake_s = 0.0;
    return;
  }
  const double kd = static_cast<double>(k);  // exact: k <= 200
  if (kd < vv_a) {
    // Triangular profile: accelerate for half the distance, brake for the other half.
    const double r = std::sqrt(kd / a);
    travel_s = 2.0 * r;
    brake_s = r;
    return;
  }
  // Trapezoidal profile: cruise at v; braking starts after k / v seconds.
  travel_s = kd / v + v / a;
  brake_s = kd / v;
}

}  // namespace

MotionTable::MotionTable(int64_t speed_milli, int64_t accel_milli, int span) {
  if (speed_milli < 1 || accel_milli < 1 || span < 0) {
    bugGuard("MotionTable needs speed and acceleration >= 0.001 and span >= 0 (D16)");
  }
  const double v = static_cast<double>(speed_milli) / 1000.0;
  const double a = static_cast<double>(accel_milli) / 1000.0;
  const double vv_a = (v * v) / a;  // distance below which the car never reaches full speed
  travel_.reserve(span + 1);
  brake_.reserve(span + 1);
  for (int k = 0; k <= span; ++k) {
    double travel_s = 0.0;
    double brake_s = 0.0;
    times(k, v, a, vv_a, travel_s, brake_s);
    travel_.push_back(to_ms(travel_s));
    brake_.push_back(to_ms(brake_s));
  }
}

int64_t MotionTable::travel_ms(int k) const {
  check(k);
  return travel_[k];
}

int64_t MotionTable::brake_ms(int k) const {
  check(k);
  return brake_[k];
}

void MotionTable::check(int k) const {
  // Python raises ValueError here; callers only pass distances between floors of the car.
  if (k < 0 || k > span()) bugGuard("MotionTable distance outside 0..span");
}

}  // namespace elevator
