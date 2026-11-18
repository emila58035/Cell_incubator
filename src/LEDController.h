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
  bool enabled_ = false;
  LightPattern pattern_ = LightPattern::Up;
};
