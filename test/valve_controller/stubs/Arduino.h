#pragma once

#include <cmath>
#include <cstdint>
#include <string>

constexpr int OUTPUT = 1;
constexpr int HIGH = 1;
constexpr int LOW = 0;

uint32_t millis();
void pinMode(int pin, int mode);
void digitalWrite(int pin, int value);

struct TestSerial {
  void println(const char *) {}
  template <typename... Args>
  void printf(const char *, Args...) {}
  int available() const { return static_cast<int>(input.size()); }
  int read() {
    if (input.empty()) return -1;
    const int value = input.front();
    input.erase(0, 1);
    return value;
  }
  std::string input;
};

extern TestSerial Serial;
