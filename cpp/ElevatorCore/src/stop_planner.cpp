// Python: elevator/core/planner.py (annex A of docs/decisions.md, D7, refined by C1, C2 and C4).
#include "stop_planner.h"

#include <algorithm>
#include <cstdlib>

namespace elevator {

namespace {

// Python StopPlanner._seq used as sort key; stable_sort keeps Python's stable sorted() behaviour.
void sortBySeq(std::vector<PlanPassenger>& passengers) {
  std::stable_sort(passengers.begin(), passengers.end(),
                   [](const PlanPassenger& a, const PlanPassenger& b) { return a.seq < b.seq; });
}

}  // namespace

Anchor AnchorResolver::resolve(const MotionState& state, int64_t now_ms, const MotionTable& table,
                               const CarSpec& car, const std::vector<int>& reference_queue,
                               const PlanPassenger* newcomer) {
  if (!state.moving) return stoppedAt(state.floor, reference_queue, newcomer);

  const int distance = std::abs(state.target - state.floor);
  const int64_t elapsed = now_ms - state.t0_ms;
  if (elapsed >= table.travel_ms(distance)) {
    // [C2] The car has physically arrived: it is stopped at its target.
    return stoppedAt(state.target, reference_queue, newcomer);
  }

  const int direction = sign(static_cast<int64_t>(state.target) - state.floor);
  if (elapsed > table.brake_ms(distance)) {
    // [C2] Braking toward the target has begun: the target is a forced stop.
    return Anchor{state.target, direction, true};
  }

  // First served floor ahead whose braking point has not been passed yet.
  // k = distance always qualifies (checked above), so the loop always returns.
  for (int k = 1; k <= distance; ++k) {
    const int floor = state.floor + direction * k;
    if (car.servesFloor(floor) && elapsed <= table.brake_ms(k)) return Anchor{floor, direction, false};
  }
  bugGuard("no reachable floor found for a moving car");
}

Anchor AnchorResolver::stoppedAt(int floor, const std::vector<int>& reference_queue,
                                 const PlanPassenger* newcomer) {
  // Direction toward the first other floor of the reference queue, else toward the newcomer's src
  // (or its dst when src is this floor), else up [C4].
  for (int queued : reference_queue) {
    if (queued != floor) return Anchor{floor, sign(static_cast<int64_t>(queued) - floor), true};
  }
  if (newcomer != nullptr) {
    if (newcomer->src != floor) return Anchor{floor, sign(static_cast<int64_t>(newcomer->src) - floor), true};
    return Anchor{floor, sign(static_cast<int64_t>(newcomer->dst) - floor), true};
  }
  return Anchor{floor, 1, true};
}

bool StopPlanner::plan(const Anchor& anchor, std::vector<PlanPassenger> riders, std::vector<PlanPassenger> waiting,
                       Plan& out) {
  // Work on copies sorted by assignment order: exits and boards are listed in seq order.
  std::vector<PlanPassenger>& riders_left = riders;
  std::vector<PlanPassenger>& waiting_left = waiting;
  sortBySeq(riders_left);
  sortBySeq(waiting_left);
  out.stops.clear();
  const int directions[3] = {anchor.direction, -anchor.direction, anchor.direction};
  for (int pass_index = 0; pass_index < 3; ++pass_index) {
    const int direction = directions[pass_index];
    for (int floor : passFloors(pass_index, direction, anchor, riders_left, waiting_left)) {
      PlannedStop stop;
      stop.floor = floor;
      std::vector<PlanPassenger> riders_next;
      for (const PlanPassenger& rider : riders_left) {
        if (rider.dst == floor) {
          stop.exits.push_back(rider.pid);
        } else {
          riders_next.push_back(rider);
        }
      }
      // Everyone waiting here boards, whatever their direction (D7).
      std::vector<PlanPassenger> waiting_next;
      for (const PlanPassenger& passenger : waiting_left) {
        if (passenger.src == floor) {
          stop.boards.push_back(passenger.pid);
          riders_next.push_back(passenger);
        } else {
          waiting_next.push_back(passenger);
        }
      }
      sortBySeq(riders_next);
      riders_left = riders_next;
      waiting_left = waiting_next;
      out.stops.push_back(stop);
    }
  }
  return riders_left.empty() && waiting_left.empty();
}

std::vector<int> StopPlanner::passFloors(int pass_index, int direction, const Anchor& anchor,
                                         const std::vector<PlanPassenger>& riders,
                                         const std::vector<PlanPassenger>& waiting) {
  const int64_t x = anchor.floor;
  const bool first_pass = pass_index == 0;
  std::vector<int> floors;
  for (const PlanPassenger& rider : riders) {
    if (!first_pass || (rider.dst - x) * direction >= 0) floors.push_back(rider.dst);
  }
  for (const PlanPassenger& passenger : waiting) {
    if (passenger.direction() == direction && (!first_pass || (passenger.src - x) * direction >= 0)) {
      floors.push_back(passenger.src);
      floors.push_back(passenger.dst);
    }
    if (first_pass && anchor.stopped && passenger.src == anchor.floor) {
      // [C1] A stopped car takes everyone waiting at its floor first, whatever their direction.
      floors.push_back(passenger.src);
    }
  }
  // Python builds a set and sorts it: sort, then drop duplicates, then reverse when going down.
  std::sort(floors.begin(), floors.end());
  floors.erase(std::unique(floors.begin(), floors.end()), floors.end());
  if (direction < 0) std::reverse(floors.begin(), floors.end());
  return floors;
}

}  // namespace elevator
