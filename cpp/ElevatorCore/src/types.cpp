// Small helpers of the value types declared in types.h.
#include "types.h"

#include <algorithm>
#include <cstdio>
#include <cstdlib>

namespace elevator {

void bugGuard(const char* what) {
  // stderr is the serial port on the ESP32 and the captured stderr of alloc_cli on the PC.
  std::fprintf(stderr, "ElevatorCore internal error: %s\n", what);
  std::abort();
}

static bool containsSorted(const std::vector<int>& sorted, int floor) {
  return std::binary_search(sorted.begin(), sorted.end(), floor);
}

bool CarSpec::servesFloor(int floor) const { return containsSorted(floors, floor); }

bool CarSpec::serves(int src, int dst) const { return servesFloor(src) && servesFloor(dst); }

int FleetConfig::indexOf(const std::string& id) const {
  for (size_t index = 0; index < cars.size(); ++index) {
    if (cars[index].id == id) return static_cast<int>(index);
  }
  return -1;
}

bool StateMsg::operator==(const StateMsg& other) const {
  // Unknown sensors compare equal only to unknown sensors, as None == None in Python.
  return elevator_id == other.elevator_id && time_ms == other.time_ms && floor == other.floor &&
         queue == other.queue && has_persons == other.has_persons &&
         (!has_persons || persons == other.persons) && has_load == other.has_load &&
         (!has_load || load_kg == other.load_kg);
}

std::vector<int> Plan::queue() const {
  std::vector<int> floors;
  floors.reserve(stops.size());
  for (const PlannedStop& stop : stops) floors.push_back(stop.floor);
  return floors;
}

bool findTime(const TimeList& times, const std::string& pid, int64_t& out) {
  for (const auto& entry : times) {
    if (entry.first == pid) {
      out = entry.second;
      return true;
    }
  }
  return false;
}

const char* methodName(Method method) {
  switch (method) {
    case Method::Cost:
      return "cost";
    case Method::RoundRobin:
      return "round_robin";
    case Method::Nearest:
      return "nearest";
  }
  return "cost";  // unreachable: every enumerator is handled above
}

bool parseMethod(const std::string& name, Method& out) {
  if (name == "cost") {
    out = Method::Cost;
  } else if (name == "round_robin") {
    out = Method::RoundRobin;
  } else if (name == "nearest") {
    out = Method::Nearest;
  } else {
    return false;
  }
  return true;
}

}  // namespace elevator
