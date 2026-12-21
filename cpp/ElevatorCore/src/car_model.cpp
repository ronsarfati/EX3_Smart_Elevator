// Python: elevator/core/car_model.py, method by method in the same order.
#include "car_model.h"

#include <algorithm>
#include <cstdlib>
#include <utility>

namespace elevator {

const char* phaseName(ModelPhase phase) {
  switch (phase) {
    case ModelPhase::IDLE:
      return "IDLE";
    case ModelPhase::OPENING:
      return "OPENING";
    case ModelPhase::AT_FLOOR:
      return "AT_FLOOR";
    case ModelPhase::MOVING:
      return "MOVING";
  }
  return "IDLE";  // unreachable: every enumerator is handled above
}

CarModel::CarModel(std::shared_ptr<const CarSpec> spec, std::shared_ptr<const MotionTable> table)
    : spec_(std::move(spec)),
      table_(std::move(table)),
      // Initial state (R45): idle at the initial floor since time 0, nobody assigned.
      phase_(ModelPhase::IDLE),
      floor_(spec_->initial_floor),
      t0_ms_(0),
      target_(spec_->initial_floor),
      t_open_ms_(0),
      exchange_end_ms_(0),
      has_last_state_(false),
      queue_mismatches_(0),
      persons_mismatches_(0) {}

// ----- queries -----

MotionState CarModel::motionState() const {
  if (phase_ == ModelPhase::MOVING) return MotionState::movingFrom(floor_, t0_ms_, target_);
  return MotionState::stopped(floor_);
}

int CarModel::firstReachableFloor(int64_t now_ms) const { return anchor(now_ms, nullptr).floor; }

CarEvaluation CarModel::evaluate(const Request& request, int64_t seq) const {
  if (!spec_->serves(request.src, request.dst)) return CarEvaluation::notEligible(elevator_id());
  const int64_t now = request.time_ms;
  const Timeline before = TimelineEstimator::estimate(*this, computePlan(now, nullptr), now);
  CarModel trial = copy();
  trial.assign(request, seq);
  const Timeline after = TimelineEstimator::estimate(trial, trial.plan(), now);
  int64_t arrival = 0;
  // The newcomer is always in the plan, so its drop-off time exists (Python would raise KeyError).
  if (!findTime(after.dropoff_ms, request.request_id, arrival)) bugGuard("newcomer missing from its own plan");
  CarEvaluation evaluation;
  evaluation.elevator_id = elevator_id();
  evaluation.eligible = true;
  evaluation.capacity_ok = after.capacity_ok;
  evaluation.cost_ms = (arrival - now) + addedDelay(before, after);
  evaluation.distance = std::abs(static_cast<int64_t>(firstReachableFloor(now)) - request.src);
  evaluation.arrival_ms = arrival;
  evaluation.queue = trial.plan().queue();
  return evaluation;
}

// ----- changes -----

void CarModel::assign(const Request& request, int64_t seq) {
  const int64_t now = request.time_ms;
  const PlanPassenger newcomer{request.request_id, request.src, request.dst, seq};
  if (phase_ == ModelPhase::AT_FLOOR && newcomer.src == floor_ && now < exchange_end_ms_ && hasRoom()) {
    // Rule 1: doors still open, the newcomer boards now (D21).
    riders_.push_back(newcomer);  // largest seq so far: the list stays in seq order
    exchange_end_ms_ += spec_->board_ms;
    replan(now, &newcomer);
    return;
  }

  waiting_.push_back(newcomer);
  replan(now, &newcomer);
  const int first_floor = plan_.stops[0].floor;  // never empty: the newcomer is in it
  if (phase_ == ModelPhase::IDLE) {
    if (first_floor == floor_) {
      startOpening(now);
    } else {
      startMoving(floor_, now, first_floor);
    }
  } else if (phase_ == ModelPhase::AT_FLOOR && first_floor == floor_ && hasRoom()) {
    // Doors assumed closing: they reopen (D21).
    startOpening(now);
  } else if (phase_ == ModelPhase::MOVING && first_floor != target_) {
    // A nearer stop is always reachable (the anchor allows it only before braking, 2.3).
    target_ = first_floor;
  }
}

void CarModel::applyState(const StateMsg& state) {
  if (isDuplicate(state)) return;  // exact duplicate of the last report of this car
  last_state_ = state;
  has_last_state_ = true;
  const int64_t t = state.time_ms;
  const int f = state.floor;
  const std::vector<int>& q = state.queue;
  if (!q.empty() && q[0] == f) {
    doorsOpen(t, f, q);
  } else if (!q.empty()) {
    departure(t, f, q, state);
  } else {
    closedIdle(t, f);
  }
}

// ----- private helpers -----

void CarModel::doorsOpen(int64_t t, int f, const std::vector<int>& q) {
  // Doors fully open at f: riders for f leave, waiting passengers at f board up to capacity.
  int64_t exits = 0;
  std::vector<PlanPassenger> staying;
  for (const PlanPassenger& passenger : riders_) {
    if (passenger.dst == f) {
      ++exits;
    } else {
      staying.push_back(passenger);
    }
  }
  riders_ = staying;
  const std::vector<PlanPassenger> boards = boardOrForget(f);
  phase_ = ModelPhase::AT_FLOOR;
  floor_ = f;
  t_open_ms_ = t;
  exchange_end_ms_ = t + (exits + static_cast<int64_t>(boards.size())) * spec_->board_ms;
  replan(t, nullptr);
  const std::vector<int> expected(q.begin() + 1, q.end());
  if (plan_.queue() != expected) ++queue_mismatches_;
}

void CarModel::departure(int64_t t, int f, const std::vector<int>& q, const StateMsg& state) {
  // The car leaves f toward q[0]; late passengers at f board or are forgotten [C5].
  boardOrForget(f);
  startMoving(f, t, q[0]);
  replan(t, nullptr);
  if (plan_.queue() != q) ++queue_mismatches_;
  if (state.has_persons && state.persons != static_cast<int64_t>(riders_.size())) {
    ++persons_mismatches_;  // counted, never corrected
  }
}

void CarModel::closedIdle(int64_t t, int f) {
  // Doors closed at f with nothing to do.
  boardOrForget(f);
  phase_ = ModelPhase::IDLE;
  floor_ = f;
  t0_ms_ = t;
  replan(t, nullptr);
  if (!plan_.isEmpty()) ++queue_mismatches_;
}

std::vector<PlanPassenger> CarModel::boardOrForget(int f) {
  // Waiting passengers at f board in seq order while there is room; the others are forgotten (refused
  // by the car, a retry request will come, D8). Returns those who boarded.
  std::vector<PlanPassenger> boards;
  std::vector<PlanPassenger> remaining;
  for (const PlanPassenger& passenger : waiting_) {
    if (passenger.src != f) {
      remaining.push_back(passenger);
    } else if (hasRoom()) {
      riders_.push_back(passenger);
      boards.push_back(passenger);
    }
    // else: forgotten
  }
  waiting_ = remaining;
  // A late boarder may have a smaller seq than a rider already inside: restore seq order.
  std::stable_sort(riders_.begin(), riders_.end(),
                   [](const PlanPassenger& a, const PlanPassenger& b) { return a.seq < b.seq; });
  return boards;
}

void CarModel::startOpening(int64_t now) {
  phase_ = ModelPhase::OPENING;
  t_open_ms_ = now + spec_->door_open_ms;
}

void CarModel::startMoving(int floor, int64_t t0, int target) {
  phase_ = ModelPhase::MOVING;
  floor_ = floor;
  t0_ms_ = t0;
  target_ = target;
}

Anchor CarModel::anchor(int64_t now, const PlanPassenger* newcomer) const {
  // The reference queue is the last plan held before the change being applied (design 2.3).
  return AnchorResolver::resolve(motionState(), now, *table_, *spec_, plan_.queue(), newcomer);
}

Plan CarModel::computePlan(int64_t now, const PlanPassenger* newcomer) const {
  Plan plan;
  if (!StopPlanner::plan(anchor(now, newcomer), riders_, waiting_, plan)) {
    bugGuard("passengers left after three passes of the stop planner");  // Python PlanningError
  }
  return plan;
}

void CarModel::replan(int64_t now, const PlanPassenger* newcomer) { plan_ = computePlan(now, newcomer); }

int64_t CarModel::addedDelay(const Timeline& before, const Timeline& after) {
  // Sum of the arrival delays imposed on the passengers already assigned (annex C).
  int64_t total = 0;
  for (const auto& entry : before.dropoff_ms) {
    int64_t arrival_after = 0;
    if (!findTime(after.dropoff_ms, entry.first, arrival_after)) bugGuard("passenger lost by the trial plan");
    total += arrival_after - entry.second;
  }
  return total;
}

}  // namespace elevator
