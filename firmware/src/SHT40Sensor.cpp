#include "SHT40Sensor.h"

#include <Wire.h>

#include "Config.h"

void SHT40Sensor::begin(SystemState &state) {
  Wire.begin(Config::Sht40SdaPin, Config::Sht40SclPin);
  sensor_.begin(Wire, Config::Sht40Address);
  connect(millis(), state);
}

void SHT40Sensor::update(uint32_t now, SystemState &state) {
  if (!available_) {
    if (now - lastConnectAttemptTime_ >= Config::Sht40ReconnectIntervalMs) {
      connect(now, state);
    }
    return;
  }

  if (now - lastSampleTime_ >= Config::Sht40SampleIntervalMs) {
    sample(now, state);
  }
}

bool SHT40Sensor::connect(uint32_t now, SystemState &state) {
  lastConnectAttemptTime_ = now;
  hasPreviousTemperature_ = false;
  int16_t error = sensor_.softReset();
  uint32_t serialNumber = 0;
  if (error == 0) {
    delay(10);
    error = sensor_.serialNumber(serialNumber);
  }
  available_ = error == 0;

  if (!available_) {
    state.invalidateClimate();
    Serial.printf("[SHT40] ERROR: sensor not detected at 0x%02X (error %d)\n",
                  Config::Sht40Address, error);
    return false;
  }

  Serial.printf(
      "[SHT40] Ready at 0x%02X, SDA=GPIO%d, SCL=GPIO%d, serial=0x%08lX\n",
      Config::Sht40Address, Config::Sht40SdaPin, Config::Sht40SclPin,
      static_cast<unsigned long>(serialNumber));
  sample(millis(), state);
  return true;
}

void SHT40Sensor::sample(uint32_t now, SystemState &state) {
  lastSampleTime_ = now;

  float temperature = NAN;
  float humidity = NAN;
  // High precision single shot, with the sensor's internal heater disabled.
  const int16_t error = sensor_.measureHighPrecision(temperature, humidity);
  if (error != 0) {
    available_ = false;
    hasPreviousTemperature_ = false;
    lastConnectAttemptTime_ = now;
    state.invalidateClimate();
    Serial.printf("[SHT40] ERROR: measurement failed (error %d); reconnecting\n",
                  error);
    return;
  }

  if (!isfinite(temperature) || temperature < -40.0f || temperature > 85.0f) {
    state.invalidateClimate();
    Serial.println("[SHT40] ERROR: invalid temperature");
    return;
  }

  if (hasPreviousTemperature_ &&
      fabsf(temperature - previousTemperature_) >
          Config::Sht40MaximumTemperatureStepCelsius) {
    state.invalidateClimate();
    Serial.printf(
        "[SHT40] ERROR: temperature jump %.2f -> %.2f C; sample rejected\n",
        previousTemperature_, temperature);
    return;
  }

  const bool humidityValid =
      isfinite(humidity) && humidity >= 0.0f && humidity <= 100.0f;
  state.setClimate(temperature, humidity, humidityValid);
  previousTemperature_ = temperature;
  hasPreviousTemperature_ = true;
  Serial.printf("[SHT40] Temperature=%.2f C, Humidity=%.2f %%\n", temperature,
                humidity);

  if (!humidityValid) {
    Serial.println("[SHT40] ERROR: invalid humidity");
  }
}
