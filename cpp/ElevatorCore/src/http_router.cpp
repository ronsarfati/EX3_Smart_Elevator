// HttpRouter of design 5.9 / 7.2. Validation is done by JsonCodec (same rules as Python, D25) and the
// application state (idempotency, counters, time order) by Controller; this file only dispatches.
#include "http_router.h"

#include <vector>

#include "json_codec.h"

namespace elevator {

namespace {

const char kConfigPath[] = "/config";
const char kRequestPath[] = "/request";
const char kStatePath[] = "/state";
const char kStatusPath[] = "/status";

// Reads the optional "method" parameter of POST /config. The query has the form "k1=v1&k2=v2"; method
// names contain no character that needs URL decoding, so none is done. Any other key is refused, so a
// typo such as "methd=nearest" is reported instead of silently configuring the default method.
bool methodFromQuery(const std::string& query, Method& method, std::string& error) {
  method = Method::Cost;  // design 7.2: "method optional, default cost"
  size_t start = 0;
  while (start < query.size()) {
    size_t end = query.find('&', start);
    if (end == std::string::npos) end = query.size();
    const std::string pair = query.substr(start, end - start);
    start = end + 1;
    if (pair.empty()) continue;  // tolerate "a=1&&b=2" and a trailing '&'
    const size_t equal = pair.find('=');
    const std::string key = pair.substr(0, equal);
    const std::string value = equal == std::string::npos ? std::string() : pair.substr(equal + 1);
    if (key != "method") {
      error = "unknown query parameter '" + key + "' (only 'method' is accepted)";
      return false;
    }
    if (!parseMethod(value, method)) {
      error = "method must be one of cost, round_robin, nearest, got '" + value + "'";
      return false;
    }
  }
  return true;
}

// The identity of a request message for the idempotency check (design 7.2): the parsed fields rather than
// the raw text, so a client resending the same request with other spacing or "3.10" instead of "3.1" is
// still recognised as the same message. time_ms is what the algorithm uses (D16).
std::string canonicalRequest(const Request& request) {
  return request.request_id + '\n' + std::to_string(request.time_ms) + '\n' + std::to_string(request.src) + '\n' +
         std::to_string(request.dst);
}

std::string okConfig(Method method, size_t elevators) {
  return std::string("{\"ok\":true,\"method\":\"") + methodName(method) + "\",\"elevators\":" +
         std::to_string(elevators) + "}";
}

}  // namespace

HttpReply HttpRouter::route(const std::string& method, const std::string& path, const std::string& query,
                            const std::string& body) {
  const bool is_post = method == "POST";
  if (path == kStatusPath) {
    if (method != "GET") return reject(kMethodNotAllowed, JsonCodec::error("use GET for " + path));
    return getStatus();
  }
  if (path != kConfigPath && path != kRequestPath && path != kStatePath) {
    return reject(kNotFound, JsonCodec::error("unknown path '" + path + "'"));
  }
  if (!is_post) return reject(kMethodNotAllowed, JsonCodec::error("use POST for " + path));
  if (body.size() > JsonCodec::kMaxBodyBytes) {
    return reject(kPayloadTooLarge, JsonCodec::error("body larger than " + std::to_string(JsonCodec::kMaxBodyBytes) +
                                                     " bytes"));
  }
  if (path == kConfigPath) return postConfig(query, body);
  if (path == kRequestPath) return postRequest(body);
  return postState(body);
}

HttpReply HttpRouter::postConfig(const std::string& query, const std::string& body) {
  Method method = Method::Cost;
  std::string error;
  if (!methodFromQuery(query, method, error)) return reject(kBadRequest, JsonCodec::error(error));
  FleetConfig config;
  std::vector<std::string> errors;
  if (!JsonCodec::parseConfig(body, config, errors)) return reject(kBadRequest, JsonCodec::errors(errors));
  if (!controller_.configure(config, method, error)) return reject(kBadRequest, JsonCodec::error(error));
  return HttpReply{kOk, okConfig(method, config.cars.size())};
}

HttpReply HttpRouter::postRequest(const std::string& body) {
  // 409 before any validation: a request cannot even be checked (K§13.6) without the building.
  if (!controller_.isConfigured()) {
    return reject(kNotConfigured, JsonCodec::error("not configured: send POST /config first"));
  }
  Request request;
  std::vector<std::string> errors;
  if (!JsonCodec::parseRequest(body, controller_.config(), request, errors)) {
    return reject(kBadRequest, JsonCodec::errors(errors));
  }
  std::string elevator_id;
  std::string error;
  // handleRequest counts its own rejections (duplicate ID with another body, time order).
  const int status = controller_.handleRequest(request, canonicalRequest(request), elevator_id, error);
  if (status != Controller::kOk) return HttpReply{status, JsonCodec::error(error)};
  return HttpReply{kOk, JsonCodec::response(request.request_id, elevator_id)};
}

HttpReply HttpRouter::postState(const std::string& body) {
  if (!controller_.isConfigured()) {
    return reject(kNotConfigured, JsonCodec::error("not configured: send POST /config first"));
  }
  StateMsg state;
  std::vector<std::string> errors;
  if (!JsonCodec::parseState(body, controller_.config(), state, errors)) {
    return reject(kBadRequest, JsonCodec::errors(errors));
  }
  bool duplicate = false;
  std::string error;
  // onState counts its own rejections (message older than the last one).
  if (!controller_.onState(state, duplicate, error)) return HttpReply{kBadRequest, JsonCodec::error(error)};
  return HttpReply{kOk, duplicate ? "{\"ok\":true,\"duplicate\":true}" : "{\"ok\":true,\"duplicate\":false}"};
}

HttpReply HttpRouter::getStatus() const { return HttpReply{kOk, JsonCodec::status(controller_.status())}; }

HttpReply HttpRouter::reject(int status, const std::string& body) {
  controller_.countError();
  return HttpReply{status, body};
}

}  // namespace elevator
