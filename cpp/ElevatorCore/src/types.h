// Plain value types shared by the whole C++ allocation core (design 4.5, 5.9).
//
// Each struct mirrors a Python value object of elevator/domain or elevator/core with the same field
// names, so the two implementations can be read side by side. Every time is an int64_t number of
// milliseconds (D16): after the motion tables are built, the algorithm only adds and compares integers,
// which is why Python and C++ give exactly the same results.
//
// Naming rule of the C++ port: data fields and read-only getters keep the Python names (snake_case,
// e.g. t0_ms), behaviour methods use camelCase as in the design (e.g. applyState).
#pragma once

#include <cmath>
#include <cstdint>
#include <string>
#include <utility>
#include <vector>

namespace elevator {

// D18: the contract gives no passenger weight, so every passenger weighs 75 kg.
constexpr int kPassengerKg = 75;
// Design C9: limits that keep motion tables and the fleet small enough for the ESP32.
constexpr int kMaxFloorSpan = 200;
constexpr int kMaxElevators = 16;
// C++-only guards (not in the Python validator): converting a larger JSON number to int or int64_t would
// be undefined behaviour in C++, while Python integers are unbounded. Both limits are far beyond any
// real building or simulated day, so they never change a result; the codec rejects larger values.
constexpr int64_t kMaxAbsFloor = 1000000;    // |floor| of every building or car floor
constexpr double kMaxDecimalInput = 1.0e9;   // largest value given to to_ms (seconds, floors/s, ...)

// elevator/timeutil.py to_ms: round decimal seconds (or any decimal input) to thousandths, once,
// at load time. Compiled with -ffp-contract=off so x * 1000.0 + 0.5 is two IEEE operations, as in Python.
inline int64_t to_ms(double x) { return static_cast<int64_t>(std::floor(x * 1000.0 + 0.5)); }

// elevator/core/planner.py sign: +1, -1 or 0.
inline int sign(int64_t x) {
  if (x > 0) return 1;
  if (x < 0) return -1;
  return 0;
}

// Stops the program on a broken internal invariant. Python raises an exception in the same places
// (ValueError, PlanningError) and the run stops with exit code 1; the C++ port is built without
// exceptions, so it reports the bug and aborts instead. Never reached with validated input.
[[noreturn]] void bugGuard(const char* what);

// elevator/domain/config.py ElevatorSpec, reduced to what the algorithm needs (already in integers).
struct CarSpec {
  std::string id;
  std::vector<int> floors;  // sorted, unique (FloorSet)
  int initial_floor = 0;
  int capacity = 1;  // min(max_persons, floor(max_weight_kg / 75)) (D18)
  int64_t door_open_ms = 0;
  int64_t door_close_ms = 0;
  int64_t board_ms = 0;  // boarding mean: the only boarding value the algorithm uses (D20)
  int64_t speed_milli = 1;
  int64_t accel_milli = 1;

  // Python ElevatorSpec.serves_floor (binary search in the sorted floors, like FloorSet.contains).
  bool servesFloor(int floor) const;
  // Python ElevatorSpec.serves: the car stops at both floors of a trip (K§13.6, K§13.8).
  bool serves(int src, int dst) const;
  // Python FloorSet.span: highest minus lowest floor of this car.
  int span() const { return floors.back() - floors.front(); }
};

// elevator/domain/config.py BuildingConfig, reduced to what the core and the validation need.
struct FleetConfig {
  std::vector<CarSpec> cars;         // configuration order = tie-breaker everywhere (D16, D22)
  std::vector<int> building_floors;  // sorted, unique

  // Position of the car in configuration order, or -1 for an unknown ID.
  int indexOf(const std::string& id) const;
};

// elevator/domain/messages.py Request (K§9).
struct Request {
  std::string request_id;
  int64_t time_ms = 0;
  int src = 0;
  int dst = 0;
};

// elevator/domain/messages.py ElevatorState (K§8). The optional sensors carry a has_ flag
// instead of Python's None.
struct StateMsg {
  std::string elevator_id;
  int64_t time_ms = 0;
  int floor = 0;
  std::vector<int> queue;
  bool has_persons = false;
  int64_t persons = 0;
  bool has_load = false;
  double load_kg = 0.0;

  // Field-by-field equality, like the Python dataclass (used to ignore exact duplicates).
  bool operator==(const StateMsg& other) const;
  bool operator!=(const StateMsg& other) const { return !(*this == other); }
};

// elevator/core/planner.py PlanPassenger: a passenger as the planner sees it.
struct PlanPassenger {
  std::string pid;
  int src = 0;
  int dst = 0;
  int64_t seq = 0;  // global assignment order

  int direction() const { return sign(static_cast<int64_t>(dst) - src); }
};

// elevator/core/planner.py PlannedStop: who leaves, then who boards (IDs in seq order).
struct PlannedStop {
  int floor = 0;
  std::vector<std::string> exits;
  std::vector<std::string> boards;
};

// elevator/core/planner.py Plan: ordered stops of one car (an empty plan is Plan.EMPTY).
struct Plan {
  std::vector<PlannedStop> stops;

  std::vector<int> queue() const;
  bool isEmpty() const { return stops.empty(); }
};

// elevator/core/planner.py Anchor: (p, d, stopped) of design 2.3.
struct Anchor {
  int floor = 0;
  int direction = 1;  // +1 or -1
  bool stopped = true;
};

// elevator/core/planner.py MotionState: stopped at floor, or moving from floor toward target.
struct MotionState {
  bool moving = false;
  int floor = 0;
  int64_t t0_ms = 0;
  int target = 0;

  static MotionState stopped(int floor) { return MotionState{false, floor, 0, floor}; }
  static MotionState movingFrom(int floor, int64_t t0_ms, int target) {
    return MotionState{true, floor, t0_ms, target};
  }
};

// A passenger ID -> time list kept in plan order (replaces Python's insertion-ordered dict).
using TimeList = std::vector<std::pair<std::string, int64_t>>;

// elevator/core/timeline.py Timeline: result of an estimate.
struct Timeline {
  TimeList dropoff_ms;
  TimeList pickup_ms;
  std::vector<int64_t> stop_open_ms;
  bool capacity_ok = true;
};

// Looks up pid in a TimeList; false when absent.
bool findTime(const TimeList& times, const std::string& pid, int64_t& out);

// elevator/core/car_model.py CarEvaluation. A non-eligible car has no numbers (null on the wire,
// None in Python): the has_numbers flag is simply `eligible`.
struct CarEvaluation {
  std::string elevator_id;
  bool eligible = false;
  bool capacity_ok = false;
  int64_t cost_ms = 0;
  int64_t distance = 0;
  int64_t arrival_ms = 0;
  std::vector<int> queue;

  static CarEvaluation notEligible(const std::string& elevator_id) {
    CarEvaluation evaluation;
    evaluation.elevator_id = elevator_id;
    return evaluation;
  }
};

// elevator/core/allocators.py Decision (the compared wire part only).
struct Decision {
  std::string request_id;
  std::string elevator_id;
  bool overflow = false;
  std::vector<CarEvaluation> evaluations;
};

// The three allocation methods (D3, D22).
enum class Method { Cost, RoundRobin, Nearest };

// "cost", "round_robin" or "nearest" (the Python allocator names).
const char* methodName(Method method);
// Parses a method name; false for an unknown name.
bool parseMethod(const std::string& name, Method& out);

}  // namespace elevator
