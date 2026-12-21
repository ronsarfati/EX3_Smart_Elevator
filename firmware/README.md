# ESP32 firmware (To Do 11)

The sketch `elevator_esp32/elevator_esp32.ino` turns the ESP32 into the allocation server of the simulator:

- it creates its **own WiFi access point** (SSID and password from `secrets.h`), so the demo needs neither
  campus WiFi nor Internet (D11);
- it serves the ESP HTTP API of `docs/design.md` §7.2 on `http://192.168.4.1:80`:
  `POST /config?method=cost|round_robin|nearest`, `POST /request`, `POST /state`, `GET /status`;
- every request goes to `elevator::HttpRouter::route` from `cpp/ElevatorCore`, the **same C++ code** that the
  fake ESP runs on the PC (`python3 -m elevator fake-esp`), and which is tested against the Python allocator
  (`tests/equivalence/`). The sketch itself is only WiFi / WebServer glue: no algorithm code;
- it prints each request on the serial port (method, path, HTTP status, compute time in microseconds, reply,
  free heap) and flashes the on-board RGB LED blue on each allocation decision.

Target board: **Waveshare ESP32-C6-Zero** (ESP32-C6, native USB-C, WS2812 RGB LED on GPIO8, BOOT and RST
buttons). Any ESP32 with WiFi works with its own FQBN (D28; not the ESP32-H2 or P4, which have no WiFi).

## Wiring

Only a **USB-C data cable** between the board and the Mac (it powers the board and carries upload and serial).
No other component.

## One-time setup

```
# arduino-cli and the Espressif core (already done on the development Mac: arduino-cli 1.6.1, esp32:esp32 4.0.0)
brew install arduino-cli
arduino-cli config init
arduino-cli config add board_manager.additional_urls https://espressif.github.io/arduino-esp32/package_esp32_index.json
arduino-cli core update-index
arduino-cli core install esp32:esp32

# WiFi credentials of the access point (secrets.h is ignored by git, D33)
cp firmware/elevator_esp32/secrets.example.h firmware/elevator_esp32/secrets.h
# then edit secrets.h: AP_SSID (1-32 characters) and AP_PASSWORD (8-63 characters, checked at compile time)
```

ArduinoJson does **not** need the Library Manager: the build uses the vendored single header
`cpp/third_party/ArduinoJson.h` (v7.4.3, MIT), the same file as the PC build, passed as a library folder with
`--library cpp/third_party`.

## Compile

All commands run from the repository root.

```
arduino-cli compile \
  --fqbn esp32:esp32:esp32c6:CDCOnBoot=cdc \
  --library cpp/ElevatorCore \
  --library cpp/third_party \
  --build-property compiler.cpp.extra_flags=-ffp-contract=off \
  --warnings all \
  firmware/elevator_esp32
```

- `esp32:esp32:esp32c6` is the generic ESP32-C6 board; `CDCOnBoot=cdc` sends `Serial` to the native USB-C port
  (without it the serial output goes to the UART pins and nothing appears on the Mac).
- `-ffp-contract=off` is the flag of the PC build (design §3): no fused multiply-add, same arithmetic as the PC.
- Expected result (measured on 21/12/2026, no warning):
  `Sketch uses 1188237 bytes (90%) of program storage space. Maximum is 1310720 bytes.`
  `Global variables use 45156 bytes (13%) of dynamic memory, leaving 282524 bytes for local variables.`

The board-specific FQBN `esp32:esp32:waveshare_esp32_c6_zero` also compiles (same size). Careful: on that board
USB CDC is **on by default**, and its menu option `CDCOnBoot=cdc` means *Disabled*, so use it without options.

Automated check (slow, about 30 s with a warm cache; compiles a temporary copy with `secrets.example.h`):

```
FIRMWARE_BUILD=1 python3 -m unittest tests.link.test_firmware_build -v
```

## Upload

```
arduino-cli board list                      # the board appears as /dev/cu.usbmodemXXXX
arduino-cli upload -p /dev/cu.usbmodemXXXX --fqbn esp32:esp32:esp32c6:CDCOnBoot=cdc firmware/elevator_esp32
```

`upload` sends the binary of the last `compile` with the same FQBN. Compile and upload in one step:
add `--upload -p /dev/cu.usbmodemXXXX` to the compile command above. When only one board is connected,
`-p /dev/cu.usbmodem*` lets the shell fill in the name.

**Download mode**, if the upload cannot connect (`Failed to connect`, `No serial data received`) or the port does
not appear: hold **BOOT**, press and release **RST**, release **BOOT**, then upload again. After the upload, press
**RST** once to start the new firmware (the port name may change: run `arduino-cli board list` again).

## Serial monitor

```
arduino-cli monitor -p /dev/cu.usbmodemXXXX -c baudrate=115200
```

Expected at start (press RST if the lines were printed before the monitor opened):

```
Ex3 smart elevator - ESP32 allocation server
Access point "elevator-esp32" ready, API on http://192.168.4.1:80 (POST /config, /request, /state; GET /status)
```

then one line per HTTP request, for example
`POST /request -> 200 in 2140 us | {"request_id":"R1","elevator_id":"E1"} | free heap 251328 B`.
Close the monitor (Ctrl-C) before the next upload: the port can only be opened by one program.

## Join the access point from the Mac

WiFi menu in the menu bar: choose the `AP_SSID` network and type `AP_PASSWORD`. Or in a terminal
(`en0` is the WiFi interface on most Macs; check with `networksetup -listallhardwareports`):

```
networksetup -setairportnetwork en0 <AP_SSID> <AP_PASSWORD>
```

The Mac receives an address `192.168.4.x` and **loses Internet** while connected (expected, D11).
Check the link:

```
curl http://192.168.4.1/status
```

## Run the simulator with the board

```
python3 -m elevator generate --config configs/example.config.json --traffic configs/traffic/up_peak_light.json --out requests.csv
python3 -m elevator run   --config configs/example.config.json --requests requests.csv --esp 192.168.4.1
python3 -m elevator serve --config configs/example.config.json --requests requests.csv --esp 192.168.4.1
# then open http://127.0.0.1:8000 (the GUI shows the mode: esp, or pc_fallback if the board stops answering)
```

The simulator sends `POST /config` first (full reset), then each request and state report. If the board does not
answer within 1 s, after one retry, the simulator continues with the identical Python allocator (D10) and says so.

### Automated board tests (T21)

With the Mac on the board's network, `tests/link/test_board_replay.py` replays recorded message sequences on the
Python core and on the board (`BoardDriver`) and compares every decision, then checks that `run --esp` writes an
`output.csv` identical to the local run with 0 mismatches. These tests are skipped unless `ESP_ADDR` is set:

```
ESP_ADDR=192.168.4.1 python3 -m unittest tests.link.test_board_replay -v
# manual fallback test: unplug the board while the 300-request run is going
ESP_ADDR=192.168.4.1 ESP_UNPLUG_TEST=1 python3 -m unittest tests.link.test_board_replay.BoardUnplugTest -v
```

The same commands work with the fake ESP (`python3 -m elevator fake-esp`, then `ESP_ADDR=127.0.0.1:8080`); they
have been run that way (2 passed, unplug test skipped). The real-board evidence is the scripted run recorded in
`results/board_test/` (50/50 answers, 0 mismatches, `docs/results.md` §6).

### Manual check of each route (§7.2)

The `Content-Type: application/json` header is required: with curl's default form encoding the ESP32 WebServer
treats the body as form fields and the router receives an empty body (400).

```
curl -i -X POST -H 'Content-Type: application/json' --data-binary @configs/example.config.json 'http://192.168.4.1/config?method=cost'
curl -i -X POST -H 'Content-Type: application/json' -d '{"request_id":"R1","time_s":0,"src":0,"dst":5}' http://192.168.4.1/request
curl -i http://192.168.4.1/status            # counters and last_decision
curl -i http://192.168.4.1/nothing          # 404
curl -i http://192.168.4.1/config           # 405 (GET on a POST route)
```

Compare with the same commands on the fake ESP (`python3 -m elevator fake-esp`, then `127.0.0.1:8080`): the
replies must be identical (checked on the fake ESP: 200 `{"request_id":"R1","elevator_id":"E1"}`, 404, 405).

## Troubleshooting

| Symptom | Cause and fix |
|---|---|
| `#error "firmware/elevator_esp32/secrets.h is missing"` | Create it: `cp firmware/elevator_esp32/secrets.example.h firmware/elevator_esp32/secrets.h` |
| `static assertion failed: AP_PASSWORD must have 8 to 63 characters` | WPA2 rule: lengthen the password in `secrets.h` |
| `ArduinoJson.h: No such file or directory` | `--library cpp/third_party` missing from the command |
| `ElevatorCore.h: No such file or directory` | `--library cpp/ElevatorCore` missing, or the command is not run from the repository root |
| No `/dev/cu.usbmodem*` port | Charge-only cable (use a data cable), or enter download mode (BOOT + RST) |
| Upload `Failed to connect` / port busy | Close the serial monitor, enter download mode, upload again |
| Nothing on the serial monitor | Compiled without `CDCOnBoot=cdc`; or press RST after opening the monitor |
| `ERROR: WiFi.softAP failed` on Serial | Invalid SSID/password in `secrets.h`; re-flash |
| The network does not appear | Wait 5 s after reset; check the serial output; move the Mac closer |
| `curl` times out | The Mac is not on the ESP network (it may have switched back to a known WiFi): rejoin it |
| `400` with an empty-body error | Missing `-H 'Content-Type: application/json'` |
| `409` on `/request` or `/state` | Send `POST /config` first (also after each board reset: the state is in RAM only) |
| Simulator prints `pc_fallback` | The board stopped answering (out of range, reset, Mac left the network): the run continues on the PC |
| `Sketch too big` after changes | Add `PartitionScheme=huge_app` to the FQBN options: `esp32:esp32:esp32c6:CDCOnBoot=cdc,PartitionScheme=huge_app` |
