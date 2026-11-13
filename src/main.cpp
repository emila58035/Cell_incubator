// The development build ([env:sim] in platformio.ini) swaps the two sensor
// drivers for SensorSimulator, which fabricates readings so that the telemetry
// path can be exercised on a board with no sensors attached.
#ifndef SENSOR_SIMULATION
#define SENSOR_SIMULATION 0
#endif

#include "Config.h"
#include "DisplayManager.h"
#include "FanController.h"
#include "HeaterController.h"
#include "InputManager.h"
#include "LEDController.h"
#include "SettingsStorage.h"
#include "SystemState.h"
#include "TelemetryClient.h"
#include "ValveController.h"
#if CO2_PULSE_TEST
#include "Co2PulseTest.h"
Co2PulseTest co2PulseTest;
#endif
#if SENSOR_SIMULATION
#include "SensorSimulator.h"
#else
#if SHT40_TEST
#include "SHT40Sensor.h"
#else
#include "AHT20Sensor.h"
#endif
#include "SenseAirS8Sensor.h"
#endif

SystemState systemState;
#if SENSOR_SIMULATION
SensorSimulator sensorSimulator;
#else
#if SHT40_TEST
SHT40Sensor climateSensor;
#else
AHT20Sensor climateSensor;
#endif
SenseAirS8Sensor co2Sensor;
#endif
InputManager inputManager;
HeaterController heaterController;
DisplayManager displayManager;
ValveController valveController;
LEDController ledController;
FanController fanController;
SettingsStorage settingsStorage;
TelemetryClient telemetryClient;

void setup() {
  Serial.begin(Config::DebugBaudRate);

  // Boot diagnostics. These also settle two questions that the build alone
  // cannot: how much PSRAM the module really provides, and which flash size
  // the image header reports. No delay is added on purpose - the heater pin is
  // still unconfigured at this point, so it must not stay that way longer than
  // the existing code already does.
  Serial.printf("\n[BOOT] %s rev%d, %u core(s), flash %u B, psram %u B, heap %u B\n",
                ESP.getChipModel(), (unsigned)ESP.getChipRevision(),
                (unsigned)ESP.getChipCores(),
                (unsigned)ESP.getFlashChipSize(),
                (unsigned)ESP.getPsramSize(), (unsigned)ESP.getFreeHeap());

  heaterController.begin(systemState);
  valveController.begin(systemState);
  ledController.begin(systemState);
  fanController.begin(systemState);

  settingsStorage.begin(systemState);
#if CO2_PULSE_TEST
  co2PulseTest.begin(systemState);
#endif
  displayManager.begin(systemState);
  inputManager.begin();
#if SENSOR_SIMULATION
  sensorSimulator.begin(systemState);
#else
  climateSensor.begin(systemState);
  co2Sensor.begin(systemState);
#endif

  heaterController.update(systemState);
  ledController.update(systemState);
  telemetryClient.lightPatternApplied();
  fanController.update(systemState);
  displayManager.update(systemState);

  telemetryClient.begin();
}

void loop() {
  const uint32_t now = millis();

  inputManager.update(now, systemState);
  if (systemState.settingsSaveRequested) {
    settingsStorage.saveNow(systemState);
  }
#if SENSOR_SIMULATION
  sensorSimulator.update(now, systemState);
#else
  climateSensor.update(now, systemState);
  co2Sensor.update(now, systemState);
#endif
  heaterController.update(systemState);
  displayManager.update(systemState);
#if CO2_PULSE_TEST
  co2PulseTest.update(millis(), systemState);
#else
  valveController.update(millis(), systemState);
#endif
  ledController.update(systemState);
  fanController.update(systemState);
  // Appended last on purpose: the networking modules must not shift the
  // relative timing of the control modules above.
  telemetryClient.update(now, systemState);
}
