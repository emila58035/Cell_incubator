#include <cassert>

#include <Preferences.h>
#include "LEDController.h"
#include "SettingsStorage.h"

TestSerial Serial;
uint8_t Adafruit_NeoPixel::brightness = 0;
uint32_t Adafruit_NeoPixel::pixels[256] = {};
std::vector<uint8_t> Preferences::data;

void testMasksAndBrightness() {
  SystemState state;
  LEDController controller;
  controller.begin(state);
  state.lightEnabled = true;
  state.lightBrightness = 40;
  for (uint8_t direction = 0; direction < 4; ++direction) {
    state.lightPattern = static_cast<LightPattern>(direction);
    controller.update(state);
    assert(Adafruit_NeoPixel::brightness == 40);
    bool mask[256];
    unsigned lit = 0;
    for (unsigned index = 0; index < 256; ++index) {
      const uint32_t color = Adafruit_NeoPixel::pixels[index];
      assert(color == 0 || color == 0x00FF00);
      mask[index] = color != 0;
      lit += mask[index];
    }
    assert(lit == 70);

    state.lightPattern = static_cast<LightPattern>(static_cast<uint8_t>(LightPattern::WhiteUp) + direction);
    controller.update(state);
    for (unsigned index = 0; index < 256; ++index) {
      assert(Adafruit_NeoPixel::pixels[index] == (mask[index] ? 0xFFFFFFu : 0u));
    }
  }

  state.lightPattern = LightPattern::Full;
  state.lightBrightness = 100;
  controller.update(state);
  assert(Adafruit_NeoPixel::brightness == Config::LightPixelBrightness);
  for (const auto pixel : Adafruit_NeoPixel::pixels) assert(pixel == 0xFFFFFF);

  state.lightBrightness = 5;
  controller.update(state);
  assert(Adafruit_NeoPixel::brightness == 5);
  state.lightEnabled = false;
  controller.update(state);
  for (const auto pixel : Adafruit_NeoPixel::pixels) assert(pixel == 0);
  assert(state.lightBrightness == 5);
}

void testSavedBrightness() {
  Preferences::data = {0x43, 0x4E, 0x49, 0x43, 5, 0, 0x72, 0x01, 0, 0x0A, 40, 3};
  uint32_t checksum = 2166136261u;
  for (uint8_t byte : Preferences::data) checksum = (checksum ^ byte) * 16777619u;
  for (unsigned shift = 0; shift < 32; shift += 8) Preferences::data.push_back(checksum >> shift);

  SettingsStorage storage;
  SystemState upgraded;
  storage.begin(upgraded);
  assert(upgraded.setpoint == 37 && upgraded.fanPower == 40 && upgraded.valveEnabled);
  assert(!upgraded.lightEnabled && upgraded.lightBrightness == 100 && upgraded.lightPattern == LightPattern::Right);

  upgraded.lightBrightness = 40;
  upgraded.lightPattern = LightPattern::WhiteLeft;
  assert(storage.saveNow(upgraded));
  SystemState restored;
  storage.begin(restored);
  assert(!restored.lightEnabled && restored.lightBrightness == 40 && restored.lightPattern == LightPattern::WhiteLeft);
  restored.lightEnabled = true;
  assert(restored.effectiveLightBrightness() == 40);
}

int main() {
  testMasksAndBrightness();
  testSavedBrightness();
}
