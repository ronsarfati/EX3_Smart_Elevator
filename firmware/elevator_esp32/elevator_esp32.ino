// ESP32 firmware of the Ex3 smart elevator system (design 5.9, 7.2; D2, D11, D28, D33).
//
// The board creates its own WiFi access point (no campus network, no Internet needed: D11), listens on
// http://192.168.4.1:80 and hands every HTTP request to elevator::HttpRouter, the same C++ router that
// the fake ESP runs on the PC through alloc_cli. This file is only WiFi / WebServer glue: the allocation
// algorithm, the JSON validation and the routes all live in the ElevatorCore library (cpp/ElevatorCore).
//
// Target board: Waveshare ESP32-C6-Zero (any ESP32 with WiFi works). Build and upload: firmware/README.md.

// Credentials are kept out of git (D33). Fail early with an explicit message instead of the compiler's
// "No such file or directory" when the student forgot to create the file.
#if __has_include("secrets.h")
#include "secrets.h"
#else
#error "firmware/elevator_esp32/secrets.h is missing: copy secrets.example.h to secrets.h and set AP_SSID / AP_PASSWORD"
#endif

#include <WebServer.h>
#include <WiFi.h>

#include <string>

#include <ElevatorCore.h>

// WPA2 rejects short passwords and WiFi.softAP() would then fail at run time: check it at compile time.
static_assert(sizeof(AP_SSID) - 1 >= 1 && sizeof(AP_SSID) - 1 <= 32, "AP_SSID must have 1 to 32 characters");
static_assert(sizeof(AP_PASSWORD) - 1 >= 8 && sizeof(AP_PASSWORD) - 1 <= 63,
              "AP_PASSWORD must have 8 to 63 characters (WPA2)");

namespace {

constexpr unsigned long kSerialBaud = 115200;
constexpr uint16_t kHttpPort = 80;
// Address announced in design 7.2 and used by `python3 -m elevator run|serve --esp 192.168.4.1`. It is
// the ESP32 soft-AP default; setting it explicitly documents it and protects against a changed default.
const IPAddress kApAddress(192, 168, 4, 1);
const IPAddress kApNetmask(255, 255, 255, 0);
// How long the RGB LED stays on after each allocation decision (visual feedback during the demo).
constexpr unsigned long kBlinkMs = 120;

WebServer server(kHttpPort);
// One application state for the whole program, like alloc_cli: POST /config resets it (design 7.2).
elevator::Controller controller;
elevator::HttpRouter router(controller);

unsigned long ledOffAtMs = 0;
bool ledOn = false;

std::string toStd(const String& text) { return std::string(text.c_str(), text.length()); }

// WebServer has already split the URL and decoded the query into arguments; the router expects the raw
// query text, so it is rebuilt as name=value pairs. "plain" is not a query argument: it is the JSON body
// that WebServer stores under that name (only when the Content-Type is not a form encoding).
std::string rebuildQuery() {
  std::string query;
  for (int i = 0; i < server.args(); ++i) {
    if (server.argName(i) == "plain") continue;
    if (!query.empty()) query += '&';
    query += toStd(server.argName(i)) + "=" + toStd(server.arg(i));
  }
  return query;
}

// Short blue flash on every successful POST /request. Blue is used because it is the same on boards with
// RGB and GRB LED colour orders (the Waveshare C6-Zero is RGB, the Espressif DevKit is GRB).
void flashDecisionLed() {
#ifdef RGB_BUILTIN
  rgbLedWrite(RGB_BUILTIN, 0, 0, RGB_BRIGHTNESS);
  ledOn = true;
  ledOffAtMs = millis() + kBlinkMs;
#endif
}

// Non-blocking end of the flash, so the LED never delays an HTTP answer.
void updateLed() {
#ifdef RGB_BUILTIN
  if (ledOn && static_cast<long>(millis() - ledOffAtMs) >= 0) {
    rgbLedWrite(RGB_BUILTIN, 0, 0, 0);
    ledOn = false;
  }
#endif
}

// Single handler for every request (registered with onNotFound): the router decides 200/400/404/405/409/413.
void handleAnyRequest() {
  const std::string method = http_method_str(server.method());
  const std::string path = toStd(server.uri());
  const std::string query = rebuildQuery();
  const std::string body = server.hasArg("plain") ? toStd(server.arg("plain")) : std::string();

  // The compute time printed on Serial is the router only (parsing + allocation + reply), not the WiFi.
  const unsigned long startUs = micros();
  const elevator::HttpReply reply = router.route(method, path, query, body);
  const unsigned long computeUs = micros() - startUs;

  server.send(reply.status, "application/json", String(reply.body.c_str()));

  if (path == "/request" && reply.status == elevator::HttpRouter::kOk) flashDecisionLed();
  Serial.printf("%s %s%s%s -> %d in %lu us | %s | free heap %u B\n", method.c_str(), path.c_str(),
                query.empty() ? "" : "?", query.c_str(), reply.status, computeUs, reply.body.c_str(),
                static_cast<unsigned>(ESP.getFreeHeap()));
}

// Starts the access point; on failure the board keeps reporting it on Serial instead of serving nothing.
bool startAccessPoint() {
  WiFi.mode(WIFI_AP);
  if (!WiFi.softAPConfig(kApAddress, kApAddress, kApNetmask)) {
    Serial.println("ERROR: softAPConfig failed (address 192.168.4.1 not applied)");
    return false;
  }
  if (!WiFi.softAP(AP_SSID, AP_PASSWORD)) {
    Serial.println("ERROR: WiFi.softAP failed: check AP_SSID / AP_PASSWORD in secrets.h");
    return false;
  }
  return true;
}

}  // namespace

void setup() {
  Serial.begin(kSerialBaud);
  // With native USB (USB CDC on boot) the port appears only after reset: give the Mac time to reopen it so
  // the start-up lines are not lost. Bounded, so the board also starts without any computer attached.
  const unsigned long waitStartMs = millis();
  while (!Serial && millis() - waitStartMs < 2000) delay(10);

  Serial.println();
  Serial.println("Ex3 smart elevator - ESP32 allocation server");
  if (!startAccessPoint()) {
    for (;;) {
      Serial.println("Access point not started: fix the error above and re-flash.");
      delay(5000);
    }
  }

  server.onNotFound(handleAnyRequest);
  server.begin();
  Serial.printf("Access point \"%s\" ready, API on http://%s:%u (POST /config, /request, /state; GET /status)\n",
                AP_SSID, WiFi.softAPIP().toString().c_str(), kHttpPort);
}

void loop() {
  server.handleClient();
  updateLed();
}
