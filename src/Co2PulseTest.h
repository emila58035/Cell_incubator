#pragma once

#include "Config.h"
#include "SystemState.h"

// Included only by the dedicated co2_pulse_test build.
class Co2PulseTest {
 public:
  void begin(SystemState &state) {
    state.valveEnabled = false;
    Serial.println("[CO2TEST] AUTO disabled; p=one 500 ms pulse, x=abort");
  }

  void update(uint32_t now, SystemState &state) {
    state.valveEnabled = false;
    const bool readingUsable = state.co2Available && state.co2Valid &&
                              state.co2 < Config::ValveCO2threshold3;
    if (state.valveOpen &&
        (now - openedAt_ >= PulseMs || !readingUsable)) {
      close(now, state);
    }

    if (Serial.available() == 0) {
      return;
    }
    const int command = Serial.read();
    if (command == 'x') {
      if (state.valveOpen) {
        close(now, state);
      }
    } else if (command == 'p') {
      if (used_ || !readingUsable) {
        Serial.println("[CO2TEST] REJECT: pulse used or CO2 reading unsuitable");
        return;
      }
      used_ = true;
      openedAt_ = now;
      digitalWrite(Config::ValvePin, HIGH);
      state.valveOpen = true;
      state.markDisplayDirty();
      Serial.printf("[CO2TEST] OPEN t=%lu ms, co2=%lu ppm, pulse=%lu ms\n",
                    static_cast<unsigned long>(now),
                    static_cast<unsigned long>(state.co2),
                    static_cast<unsigned long>(PulseMs));
    }
  }

 private:
  static constexpr uint32_t PulseMs = 500;
  bool used_ = false;
  uint32_t openedAt_ = 0;

  void close(uint32_t now, SystemState &state) {
    digitalWrite(Config::ValvePin, LOW);
    state.valveOpen = false;
    state.markDisplayDirty();
    Serial.printf("[CO2TEST] CLOSE t=%lu ms, elapsed=%lu ms\n",
                  static_cast<unsigned long>(now),
                  static_cast<unsigned long>(now - openedAt_));
  }
};
