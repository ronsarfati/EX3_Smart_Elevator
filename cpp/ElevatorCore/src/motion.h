// Motion table of one car: travel and brake times per distance (design 2.2, annex A).
// Python: elevator/core/motion.py MotionTable.
#pragma once

#include <cstdint>
#include <vector>

namespace elevator {

class MotionTable {
 public:
  // speed_milli, accel_milli >= 1 (validation rejects smaller values, D16); span >= 0.
  MotionTable(int64_t speed_milli, int64_t accel_milli, int span);

  // Stop-to-stop travel time for k floors (0 <= k <= span).
  int64_t travel_ms(int k) const;
  // Time after departure at which braking for a stop k floors away begins.
  int64_t brake_ms(int k) const;
  // Largest distance covered by the table.
  int span() const { return static_cast<int>(travel_.size()) - 1; }

  // Whole tables, for the equivalence test (Python MotionTable.to_wire).
  const std::vector<int64_t>& travelTable() const { return travel_; }
  const std::vector<int64_t>& brakeTable() const { return brake_; }

 private:
  void check(int k) const;

  std::vector<int64_t> travel_;
  std::vector<int64_t> brake_;
};

}  // namespace elevator
