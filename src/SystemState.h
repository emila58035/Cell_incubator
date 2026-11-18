#pragma once

#include <Arduino.h>
#include "LightPattern.h"

enum class SettingsItem : uint8_t {
  SetTemperature,
  Light,
  Fan,
  Save,
  Valve,
  Count,
};

struct SystemState {
  SystemState();

  float temperature;
  float humidity;
  uint32_t co2;
  uint32_t co2SampleSequence;

  bool temperatureValid;
  bool humidityValid;
  bool co2Available;
  bool co2Valid;

  double setpoint;
  double heaterOutput;
  uint32_t heaterDuty;
  bool heatingEnabled;
  bool lightEnabled;
  uint8_t lightBrightness;  // Legacy telemetry: on=100, off=0.
  LightPattern lightPattern;
  char captureLightRun[37] = {};
  uint32_t captureLightUntil = 0;
  LightPattern captureLightPattern = LightPattern::Up;
  bool fanEnabled;
  uint8_t fanPower;
  bool valveEnabled;
  bool valveOpen;

  bool settingsDirty;
  bool settingsSaveRequested;
  bool settingsSaveFailed;

  SettingsItem settingsItem;
  bool settingsItemSelected;

  bool displayDirty;

  void invalidateClimate();
  void setClimate(float newTemperature, float newHumidity,
                  bool newHumidityValid);
  void setCo2(uint32_t newCo2, bool available, bool valid);
  void markDisplayDirty();
  bool captureLightActive() const { return captureLightRun[0] != '\0'; }
  bool effectiveLightEnabled() const { return captureLightActive() || lightEnabled; }
  LightPattern effectiveLightPattern() const {
    return captureLightActive() ? captureLightPattern : lightPattern;
  }
  void expireCaptureLight(uint32_t now) {
    if (captureLightActive() && (int32_t)(now - captureLightUntil) >= 0) {
      captureLightRun[0] = '\0';
      markDisplayDirty();
    }
  }
};
