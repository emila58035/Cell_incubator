#include "FanController.h"

#include "Config.h"

void FanController::begin(SystemState &state) {
  state.fanEnabled = false;
  state.fanPower = 0;
  pinMode(Config::FanOutputPin, OUTPUT);
  digitalWrite(Config::FanOutputPin,
               Config::FanOutputActiveLow ? HIGH : LOW);
  ledcAttach(Config::FanOutputPin, Config::FanPwmFrequency,
             Config::FanPwmResolution);
  update(state);
  Serial.printf("[FAN] Ready on GPIO%d, startup=OFF\n",
                Config::FanOutputPin);
}

void FanController::update(const SystemState &state) {
  const uint8_t controlPower = state.fanEnabled ? state.fanPower : 0;
  const uint32_t pwmPercent = controlPower == 0
                                  ? 0
                                  : map(controlPower, 1, 100, 60, 100);
  const uint32_t duty = map(pwmPercent, 0, 100, 0, Config::FanPwmMaximum);
  ledcWrite(Config::FanOutputPin, Config::FanOutputActiveLow
                                    ? Config::FanPwmMaximum - duty : duty);
}
