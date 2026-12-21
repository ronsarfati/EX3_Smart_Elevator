// The algorithm's belief about one car (design 2.5) and its evaluation of a request (design 2.7).
// Python: elevator/core/car_model.py CarModel and elevator/core/phase.py ModelPhase.
//
// The model is changed only by assign (a committed passenger) and applyState (a state report, annex B).
// Its plan is always recomputed from the passenger lists, never patched (D7).
#pragma once

#include <cstdint>
#include <memory>
#include <string>
#include <vector>

#include "motion.h"
#include "stop_planner.h"
#include "timeline.h"
#include "types.h"

namespace elevator {

// What the algorithm believes a car is doing (enumerator names = Python enum values).
enum class ModelPhase { IDLE, OPENING, AT_FLOOR, MOVING };

// "IDLE", "OPENING", "AT_FLOOR" or "MOVING" (the snapshot's phase field).
const char* phaseName(ModelPhase phase);

class CarModel {
 public:
  // spec and table are immutable and shared by every copy of the model, like in Python's copy():
  // copying a CarModel (done by evaluate for each request) then never copies the motion tables.
  CarModel(std::shared_ptr<const CarSpec> spec, std::shared_ptr<const MotionTable> table);

  // ----- read-only getters (used by TimelineEstimator, JsonCodec and tests) -----
  const std::string& elevator_id() const { return spec_->id; }
  const CarSpec& spec() const { return *spec_; }
  const MotionTable& table() const { return *table_; }
  ModelPhase phase() const { return phase_; }
  int floor() const { return floor_; }  // current floor when stopped; departure floor when MOVING
  int64_t t0_ms() const { return t0_ms_; }
  int target() const { return target_; }
  int64_t t_open_ms() const { return t_open_ms_; }
  int64_t exchange_end_ms() const { return exchange_end_ms_; }
  const std::vector<PlanPassenger>& riders() const { return riders_; }
  const std::vector<PlanPassenger>& waiting() const { return waiting_; }
  const Plan& plan() const { return plan_; }
  int64_t queue_mismatches() const { return queue_mismatches_; }
  int64_t persons_mismatches() const { return persons_mismatches_; }

  // ----- queries -----
  MotionState motionState() const;
  // p of the anchor at now_ms (used by the nearest-car method, D22).
  int firstReachableFloor(int64_t now_ms) const;
  // Cost of adding request to this car (annex C, design 2.7). Does not change *this.
  CarEvaluation evaluate(const Request& request, int64_t seq) const;
  // Independent copy (value semantics: the passenger lists are duplicated, spec and table shared).
  CarModel copy() const { return *this; }
  // True when state is an exact duplicate of the last report of this car (ignored by applyState).
  bool isDuplicate(const StateMsg& state) const { return has_last_state_ && state == last_state_; }

  // ----- changes -----
  // A passenger is committed to this car (design 2.5 assign; [C3] applies annex B at once).
  void assign(const Request& request, int64_t seq);
  // Learn from a state report (annex B, design 2.5 apply_state).
  void applyState(const StateMsg& state);

 private:
  void doorsOpen(int64_t t, int f, const std::vector<int>& q);
  void departure(int64_t t, int f, const std::vector<int>& q, const StateMsg& state);
  void closedIdle(int64_t t, int f);
  std::vector<PlanPassenger> boardOrForget(int f);
  void startOpening(int64_t now);
  void startMoving(int floor, int64_t t0, int target);
  bool hasRoom() const { return static_cast<int64_t>(riders_.size()) < spec_->capacity; }
  Anchor anchor(int64_t now, const PlanPassenger* newcomer) const;
  Plan computePlan(int64_t now, const PlanPassenger* newcomer) const;
  void replan(int64_t now, const PlanPassenger* newcomer);
  static int64_t addedDelay(const Timeline& before, const Timeline& after);

  std::shared_ptr<const CarSpec> spec_;
  std::shared_ptr<const MotionTable> table_;
  ModelPhase phase_;
  int floor_;
  int64_t t0_ms_;
  int target_;
  int64_t t_open_ms_;
  int64_t exchange_end_ms_;
  // Both lists are kept in assignment order (seq).
  std::vector<PlanPassenger> riders_;
  std::vector<PlanPassenger> waiting_;
  Plan plan_;
  bool has_last_state_;
  StateMsg last_state_;
  int64_t queue_mismatches_;
  int64_t persons_mismatches_;
};

}  // namespace elevator
