#include "HardwareSerial.h"
#include "ValveController.h"

#include "Config.h"

void ValveController::begin(SystemState &state) {
  pinMode(Config::ValvePin, OUTPUT);
  setValveOpen(state, false);
  Serial.printf("[VALVE] target=%lu ppm, resume=%lu ppm, observe=%lu ms, pulse=%lu..%lu ms, gain=%lu ppm/ms, offset=%lu ms\n",
                static_cast<unsigned long>(Config::Co2TargetPpm),
                static_cast<unsigned long>(Config::Co2ResumePpm),
                static_cast<unsigned long>(Config::ValveObserveMs),
                static_cast<unsigned long>(Config::ValveMinimumPulseMs),
                static_cast<unsigned long>(Config::ValveMaximumPulseMs),
                static_cast<unsigned long>(Config::ValveGainPpmPerMs),
                static_cast<unsigned long>(Config::ValveDoseOffsetMs));
}

void ValveController::update(uint32_t now, SystemState &state) {
  // A disabled controller or invalid reading must not leave a pulse active.
  if (!state.valveEnabled || !state.co2Available || !state.co2Valid) {
    setValveOpen(state, false);
    lastUpdateTime = now;
    trendInitialized = false;
    targetHold = true;
    return;
  }

  if (!trendInitialized) {
    lastCo2Sample = state.co2SampleSequence;
    lastTrendCo2 = state.co2;
    co2Rising = false;
    trendInitialized = true;
  } else if (lastCo2Sample != state.co2SampleSequence) {
    co2Rising = state.co2 > lastTrendCo2 + Config::Co2RisingStepPpm;
    lastCo2Sample = state.co2SampleSequence;
    lastTrendCo2 = state.co2;
  }

  if (state.co2 >= Config::Co2TargetPpm) {
    setValveOpen(state, false);
    targetHold = true;
    lastUpdateTime = now;
    return;
  }

  // Finish the active pulse before checking the interval for another pulse.
  if (valveOpen) {
    if (now - lastOpenTime >= pulseDurationMs) {
      setValveOpen(state, false);
      lastUpdateTime = now;
      Serial.printf("[VALVE] CLOSE t=%lu ms, elapsed=%lu ms\n",
                    static_cast<unsigned long>(now),
                    static_cast<unsigned long>(now - lastOpenTime));
    }
    return;
  }

  if (state.co2 < Config::Co2ResumePpm) {
    targetHold = false;
  }
  if (targetHold || now - lastUpdateTime < Config::ValveObserveMs || co2Rising) {
    return;
  }

  // Only dose what fits in the remaining gap; never round an oversized
  // minimum pulse up into an overshoot. Normally fill half of the gap.
  const uint32_t availableDoseMs =
      (Config::Co2TargetPpm - state.co2) / Config::ValveGainPpmPerMs;
  const uint32_t availablePulseMs = Config::ValveDoseOffsetMs + availableDoseMs;
  if (availablePulseMs < Config::ValveMinimumPulseMs) {
    targetHold = true;
    return;
  }
  uint32_t pulseTime = Config::ValveDoseOffsetMs + availableDoseMs / 2;
  if (pulseTime < Config::ValveMinimumPulseMs) {
    pulseTime = Config::ValveMinimumPulseMs;
  } else if (pulseTime > Config::ValveMaximumPulseMs) {
    pulseTime = Config::ValveMaximumPulseMs;
  }
  pulseValve(now, pulseTime, state);
}

void ValveController::setValveOpen(SystemState &state, bool open) {
    digitalWrite(Config::ValvePin, open ? HIGH : LOW);
    if (valveOpen == open) {
        return;
    }

    valveOpen = open;
    state.valveOpen = open;
    state.markDisplayDirty();
}

void ValveController::pulseValve(uint32_t now, uint32_t pulseTime,
                                 SystemState &state) {
    setValveOpen(state, true);
    lastOpenTime = now;
    pulseDurationMs = pulseTime;
    Serial.printf("[VALVE] OPEN t=%lu ms, co2=%lu ppm, pulse=%lu ms\n",
                  static_cast<unsigned long>(now),
                  static_cast<unsigned long>(state.co2),
                  static_cast<unsigned long>(pulseTime));
}

