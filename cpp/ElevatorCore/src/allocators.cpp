// Python: elevator/core/allocators.py.
#include "allocators.h"

namespace elevator {

bool FleetAllocator::onState(const StateMsg& state, std::string& error) { return fleet_.applyState(state, error); }

bool FleetAllocator::choose(const Request& request, Decision& out, std::string& error) const {
  std::vector<CarEvaluation> evaluations = fleet_.evaluate(request);
  std::vector<size_t> candidates;
  bool overflow = false;
  if (!fleet_.candidates(evaluations, candidates, overflow)) {
    error = "no elevator serves both floors of this request";  // Python NoEligibleCarError
    return false;
  }
  const size_t chosen = pick(request, candidates, evaluations);
  out.request_id = request.request_id;
  out.elevator_id = evaluations[chosen].elevator_id;
  out.overflow = overflow;
  out.evaluations = evaluations;
  return true;
}

bool FleetAllocator::commit(const Request& request, const std::string& elevator_id, std::string& error) {
  if (!fleet_.assign(request, elevator_id, error)) return false;
  afterCommit(elevator_id);
  return true;
}

size_t FleetAllocator::firstMinimum(const std::vector<size_t>& candidates, const std::vector<CarEvaluation>& evaluations,
                                    int64_t CarEvaluation::*key) {
  size_t best = candidates[0];
  for (size_t i = 1; i < candidates.size(); ++i) {
    // Strictly smaller only: on equal keys the earlier car in configuration order wins.
    if (evaluations[candidates[i]].*key < evaluations[best].*key) best = candidates[i];
  }
  return best;
}

size_t CostAllocator::pick(const Request& request, const std::vector<size_t>& candidates,
                           const std::vector<CarEvaluation>& evaluations) const {
  (void)request;  // part of the shared interface; the cost method needs only the evaluations
  return firstMinimum(candidates, evaluations, &CarEvaluation::cost_ms);
}

size_t NearestAllocator::pick(const Request& request, const std::vector<size_t>& candidates,
                              const std::vector<CarEvaluation>& evaluations) const {
  (void)request;  // the distance to src is already in each evaluation
  return firstMinimum(candidates, evaluations, &CarEvaluation::distance);
}

size_t RoundRobinAllocator::pick(const Request& request, const std::vector<size_t>& candidates,
                                 const std::vector<CarEvaluation>& evaluations) const {
  (void)request;
  for (size_t candidate : candidates) {
    if (fleet().config().indexOf(evaluations[candidate].elevator_id) > last_index_) return candidate;
  }
  return candidates[0];
}

void RoundRobinAllocator::afterCommit(const std::string& elevator_id) {
  // Follows the committed car, also when it was chosen by someone else (the ESP, D10).
  last_index_ = fleet().config().indexOf(elevator_id);
}

std::unique_ptr<FleetAllocator> makeAllocator(Method method, const FleetConfig& config) {
  switch (method) {
    case Method::Cost:
      return std::unique_ptr<FleetAllocator>(new CostAllocator(config));
    case Method::RoundRobin:
      return std::unique_ptr<FleetAllocator>(new RoundRobinAllocator(config));
    case Method::Nearest:
      return std::unique_ptr<FleetAllocator>(new NearestAllocator(config));
  }
  return std::unique_ptr<FleetAllocator>(new CostAllocator(config));  // unreachable: all methods handled
}

}  // namespace elevator
