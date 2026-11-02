#pragma once

#include <cmath>
#include <cstdint>

constexpr int OUTPUT = 1;
constexpr int HIGH = 1;
constexpr int LOW = 0;

uint32_t millis();
void pinMode(int pin, int mode);
void digitalWrite(int pin, int value);

struct TestSerial {
  void println(const char *) {}
};

extern TestSerial Serial;
