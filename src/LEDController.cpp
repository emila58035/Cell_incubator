#include "LEDController.h"

namespace {
const char *const LED_UP[16] = {
    "0000001111000000",
    "0000011111100000",
    "0000111111110000",
    "0001111111111000",
    "0011111111111100",
    "0111111111111110",
    "1111111111111111",
    "0000000000000000",
    "0000000000000000",
    "0000000000000000",
    "0000000000000000",
    "0000000000000000",
    "0000000000000000",
    "0000000000000000",
    "0000000000000000",
    "0000000000000000",
};

const char *const LED_DOWN[16] = {
    "0000000000000000",
    "0000000000000000",
    "0000000000000000",
    "0000000000000000",
    "0000000000000000",
    "0000000000000000",
    "0000000000000000",
    "0000000000000000",
    "0000000000000000",
    "1111111111111111",
    "0111111111111110",
    "0011111111111100",
    "0001111111111000",
    "0000111111110000",
    "0000011111100000",
    "0000001111000000",
};

const char *const LED_LEFT[16] = {
    "0000001000000000",
    "0000011000000000",
    "0000111000000000",
    "0001111000000000",
    "0011111000000000",
    "0111111000000000",
    "1111111000000000",
    "1111111000000000",
    "1111111000000000",
    "1111111000000000",
    "0111111000000000",
    "0011111000000000",
    "0001111000000000",
    "0000111000000000",
    "0000011000000000",
    "0000001000000000",
};

const char *const LED_RIGHT[16] = {
    "0000000001000000",
    "0000000001100000",
    "0000000001110000",
    "0000000001111000",
    "0000000001111100",
    "0000000001111110",
    "0000000001111111",
    "0000000001111111",
    "0000000001111111",
    "0000000001111111",
    "0000000001111110",
    "0000000001111100",
    "0000000001111000",
    "0000000001110000",
    "0000000001100000",
    "0000000001000000",
};

// The reference panel uses progressive row-major wiring, without mirroring.
uint16_t xy(uint8_t x, uint8_t y) { return y * 16 + x; }
}

void LEDController::begin(SystemState &state) {
  state.lightEnabled = false;
  strip_.begin();
  strip_.setBrightness(Config::LightPixelBrightness);
  strip_.clear();
  strip_.show();
  Serial.printf("[LIGHT] 16x16 WS2812 GPIO%d, startup=OFF\n",
                Config::LightDataPin);
}

void LEDController::update(const SystemState &state) {
  const bool enabled = state.effectiveLightEnabled();
  const LightPattern pattern = state.effectiveLightPattern();
  if (enabled_ == enabled && pattern_ == pattern) return;
  enabled_ = enabled;
  pattern_ = pattern;
  strip_.clear();
  if (enabled_) {
    if (pattern_ == LightPattern::Full) {
      strip_.fill(strip_.Color(255, 255, 255));
    } else {
      const uint32_t color = strip_.Color(0, Config::LightPixelGreenLevel, 0);
      const char *const *rows[] = {LED_UP, LED_DOWN, LED_LEFT, LED_RIGHT};
      const auto pattern = rows[static_cast<uint8_t>(pattern_)];
      for (uint8_t y = 0; y < 16; ++y)
        for (uint8_t x = 0; x < 16; ++x)
          if (pattern[y][x] == '1') strip_.setPixelColor(xy(x, y), color);
    }
  }
  strip_.show();
}
