// ESP HTTP API of design 7.2 (D10, D11, D25), shared by the firmware and the fake ESP (through alloc_cli).
//
// The router only maps (method, path, query, body) to (status, JSON body): it knows no socket, no WiFi and
// no Arduino type, so the same file runs in the ESP32 sketch (WebServer glue) and on the PC (alloc_cli
// "http" command behind elevator/remote/fake_esp.py). Routes:
//   POST /config?method=M   SimulationConfig -> full reset          200 / 400
//   POST /request           Request -> contract Response            200 / 400 / 409 (idempotent per request_id)
//   POST /state             ElevatorState                           200 / 400 / 409
//   GET  /status            counters and last decision              200
// Any other path: 404; a known path with another method: 405; a body above JsonCodec::kMaxBodyBytes: 413.
#pragma once

#include <string>

#include "controller.h"

namespace elevator {

// What the web server must send back: an HTTP status and a JSON text (content type application/json).
struct HttpReply {
  int status = 200;
  std::string body;
};

class HttpRouter {
 public:
  static constexpr int kOk = 200;
  static constexpr int kBadRequest = 400;
  static constexpr int kNotFound = 404;
  static constexpr int kMethodNotAllowed = 405;
  static constexpr int kNotConfigured = 409;
  static constexpr int kPayloadTooLarge = 413;

  // The router does not own the controller: the firmware and alloc_cli keep one Controller for the whole
  // program (alloc_cli also drives it directly with the equivalence commands).
  explicit HttpRouter(Controller& controller) : controller_(controller) {}

  // method: "GET", "POST", ...; path without the query (e.g. "/config"); query: the text after '?', possibly
  // empty (e.g. "method=nearest"); body: the raw request body (may be empty).
  HttpReply route(const std::string& method, const std::string& path, const std::string& query,
                  const std::string& body);

 private:
  HttpReply postConfig(const std::string& query, const std::string& body);
  HttpReply postRequest(const std::string& body);
  HttpReply postState(const std::string& body);
  HttpReply getStatus() const;
  // A rejected message: counted in GET /status "errors" (D25), answered with {"ok":false,...}.
  HttpReply reject(int status, const std::string& body);

  Controller& controller_;
};

}  // namespace elevator
