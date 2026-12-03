#pragma once

#include <Arduino.h>

#include "SystemState.h"

class ValveController {
public:

   void begin(SystemState &state);
   void update(uint32_t now, SystemState &state);

private:
   void setValveOpen(SystemState &state, bool open);
   void pulseValve(uint32_t now, uint32_t pulseTime, SystemState &state);
   uint32_t lastUpdateTime=0;
   uint32_t lastOpenTime=0;
   uint32_t pulseDurationMs=0;
   uint32_t lastCo2Sample=0;
   uint32_t lastTrendCo2=0;
   bool trendInitialized = false;
   bool co2Rising = false;
   bool targetHold = true;
   bool valveOpen = false;
};
