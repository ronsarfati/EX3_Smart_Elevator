// Where a car can still stop (anchor, design 2.3) and in which order it serves its stops (design 2.4).
// Python: elevator/core/planner.py AnchorResolver and StopPlanner.
#pragma once

#include <cstdint>
#include <vector>

#include "motion.h"
#include "types.h"

namespace elevator {

class AnchorResolver {
 public:
  // reference_queue = queue of the caller's last plan before the change being applied;
  // newcomer = passenger being added now, or nullptr (it only influences d of a stopped car).
  static Anchor resolve(const MotionState& state, int64_t now_ms, const MotionTable& table, const CarSpec& car,
                        const std::vector<int>& reference_queue, const PlanPassenger* newcomer);

 private:
  // Rule 2 of design 2.3 [C4].
  static Anchor stoppedAt(int floor, const std::vector<int>& reference_queue, const PlanPassenger* newcomer);
};

class StopPlanner {
 public:
  // Builds the plan from scratch (never patched, D7). Returns false if a passenger is left after the
  // three passes (Python PlanningError), which the rules make impossible (bug guard).
  // riders and waiting are taken by value: the planner works on its own copies.
  static bool plan(const Anchor& anchor, std::vector<PlanPassenger> riders, std::vector<PlanPassenger> waiting,
                   Plan& out);

 private:
  // Floors visited by one pass, in travel order. Only pass 1 filters by position.
  static std::vector<int> passFloors(int pass_index, int direction, const Anchor& anchor,
                                     const std::vector<PlanPassenger>& riders,
                                     const std::vector<PlanPassenger>& waiting);
};

}  // namespace elevator
