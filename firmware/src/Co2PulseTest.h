#pragma once

#include "Config.h"
#include "SystemState.h"

// Included only by the dedicated co2_pulse_test build.
class Co2PulseTest {
 public:
  void begin(SystemState &state) {
    state.valveEnabled = false;
    Serial.println("[CO2TEST] AUTO disabled; p=100 ms, s=50 ms, x=abort; one pulse per boot");
  }

  void update(uint32_t now, SystemState &state) {
    state.valveEnabled = false;
    const bool readingUsable = state.co2Available && state.co2Valid &&
                              state.co2 < Config::Co2TargetPpm;
    if (state.valveOpen &&
        (now - openedAt_ >= pulseMs_ || !readingUsable)) {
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
    } else if (command == 'p' || command == 's') {
      if (used_ || !readingUsable) {
        Serial.println("[CO2TEST] REJECT: pulse used or CO2 reading unsuitable");
        return;
      }
      used_ = true;
      pulseMs_ = command == 'p' ? 100 : 50;
      openedAt_ = now;
      digitalWrite(Config::ValvePin, HIGH);
      state.valveOpen = true;
      state.markDisplayDirty();
      Serial.printf("[CO2TEST] OPEN t=%lu ms, co2=%lu ppm, pulse=%lu ms\n",
                    static_cast<unsigned long>(now),
                    static_cast<unsigned long>(state.co2),
                    static_cast<unsigned long>(pulseMs_));
    }
  }

 private:
  uint32_t pulseMs_ = 0;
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
