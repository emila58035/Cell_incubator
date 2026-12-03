#pragma once

#include <cstdint>

constexpr int NEO_GRB = 0;
constexpr int NEO_KHZ800 = 0;

class Adafruit_NeoPixel {
 public:
  Adafruit_NeoPixel(int, int, int) {}
  void begin() {}
  void show() {}
  void clear() { fill(0); }
  void setBrightness(uint8_t value) { brightness = value; }
  void fill(uint32_t color) {
    for (auto &pixel : pixels) pixel = color;
  }
  void setPixelColor(uint16_t index, uint32_t color) { pixels[index] = color; }
  static uint32_t Color(uint8_t red, uint8_t green, uint8_t blue) {
    return (uint32_t(red) << 16) | (uint32_t(green) << 8) | blue;
  }

  static uint8_t brightness;
  static uint32_t pixels[256];
};
