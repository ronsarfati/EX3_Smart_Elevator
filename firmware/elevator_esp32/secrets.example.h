// Template of the WiFi access point credentials (D33).
//
// Copy this file to secrets.h in the same folder and change both values:
//   cp firmware/elevator_esp32/secrets.example.h firmware/elevator_esp32/secrets.h
// secrets.h is ignored by git (.gitignore), so the real password never reaches the public repository.
#pragma once

// Name of the network created by the ESP32 (1 to 32 characters).
#define AP_SSID "elevator-esp32"

// WPA2 password of that network: 8 to 63 characters (WiFi.softAP refuses anything shorter).
#define AP_PASSWORD "change-me-please"
