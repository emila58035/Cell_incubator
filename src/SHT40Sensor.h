#pragma once

#include <Arduino.h>
#include <SensirionI2cSht4x.h>

#include "SystemState.h"

class SHT40Sensor {
 public:
  void begin(SystemState &state);
  void update(uint32_t now, SystemState &state);

 private:
  SensirionI2cSht4x sensor_;
  bool available_ = false;
  bool hasPreviousTemperature_ = false;
  float previousTemperature_ = NAN;
  uint32_t lastSampleTime_ = 0;
  uint32_t lastConnectAttemptTime_ = 0;

  bool connect(uint32_t now, SystemState &state);
  void sample(uint32_t now, SystemState &state);
};
