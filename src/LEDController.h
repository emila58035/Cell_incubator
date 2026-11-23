#pragma once

#include <Adafruit_NeoPixel.h>

#include "Config.h"
#include "SystemState.h"

class LEDController {
 public:
  void begin(SystemState &state);
  void update(const SystemState &state);

 private:
  Adafruit_NeoPixel strip_{256, Config::LightDataPin, NEO_GRB + NEO_KHZ800};
  uint8_t brightness_ = 0;
  LightPattern pattern_ = LightPattern::Up;
};
