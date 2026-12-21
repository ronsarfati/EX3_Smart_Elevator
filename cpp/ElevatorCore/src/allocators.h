// The allocation interface and the three methods (design 2.8, D3, D10, D17, D22).
// Python: elevator/core/allocators.py.
//
// choose (const: what would you pick?) is separated from commit (the passenger is really given to a
// car), so a choice made elsewhere (the ESP, D10) can be committed. FleetAllocator is a Template Method:
// the methods share the model, the capacity filter and the evaluation, and differ only in pick.
// Python's configure() is replaced by building a new allocator with makeAllocator (full reset).
#pragma once

#include <cstddef>
#include <cstdint>
#include <memory>
#include <string>
#include <vector>

#include "fleet_model.h"
#include "types.h"

namespace elevator {

class Allocator {
 public:
  virtual ~Allocator() = default;
  virtual const char* name() const = 0;
  // Learn from a car's state report; false for an unknown car.
  virtual bool onState(const StateMsg& state, std::string& error) = 0;
  // Pick a car for request without changing the model.
  virtual bool choose(const Request& request, Decision& out, std::string& error) const = 0;
  // Give request to elevator_id (called right after choose).
  virtual bool commit(const Request& request, const std::string& elevator_id, std::string& error) = 0;
};

class FleetAllocator : public Allocator {
 public:
  explicit FleetAllocator(const FleetConfig& config) : fleet_(config) {}

  const FleetModel& fleet() const { return fleet_; }
  bool onState(const StateMsg& state, std::string& error) override;
  bool choose(const Request& request, Decision& out, std::string& error) const override;
  bool commit(const Request& request, const std::string& elevator_id, std::string& error) override;

 protected:
  // Chooses among candidates (indexes into evaluations, non-empty, in configuration order);
  // returns the chosen index into evaluations.
  virtual size_t pick(const Request& request, const std::vector<size_t>& candidates,
                      const std::vector<CarEvaluation>& evaluations) const = 0;
  // Hook called after every commit (default: nothing).
  virtual void afterCommit(const std::string& elevator_id) { (void)elevator_id; }
  // Candidate with the smallest key; on equal keys the first one, i.e. configuration order (D16).
  static size_t firstMinimum(const std::vector<size_t>& candidates, const std::vector<CarEvaluation>& evaluations,
                             int64_t CarEvaluation::*key);

 private:
  FleetModel fleet_;
};

// Least added total time (D3, annex C).
class CostAllocator : public FleetAllocator {
 public:
  using FleetAllocator::FleetAllocator;
  const char* name() const override { return "cost"; }

 protected:
  size_t pick(const Request& request, const std::vector<size_t>& candidates,
              const std::vector<CarEvaluation>& evaluations) const override;
};

// Smallest distance from the car's first reachable floor to src (D22).
class NearestAllocator : public FleetAllocator {
 public:
  using FleetAllocator::FleetAllocator;
  const char* name() const override { return "nearest"; }

 protected:
  size_t pick(const Request& request, const std::vector<size_t>& candidates,
              const std::vector<CarEvaluation>& evaluations) const override;
};

// First candidate after the last committed car in configuration order, else the first (D22).
class RoundRobinAllocator : public FleetAllocator {
 public:
  using FleetAllocator::FleetAllocator;
  const char* name() const override { return "round_robin"; }

 protected:
  size_t pick(const Request& request, const std::vector<size_t>& candidates,
              const std::vector<CarEvaluation>& evaluations) const override;
  void afterCommit(const std::string& elevator_id) override;

 private:
  int last_index_ = -1;  // configuration index of the last committed car; -1 = none yet
};

// New allocator for method on config (Python make_allocator followed by configure).
std::unique_ptr<FleetAllocator> makeAllocator(Method method, const FleetConfig& config);

}  // namespace elevator
