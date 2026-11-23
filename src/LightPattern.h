#pragma once
#include <stdint.h>

enum class LightPattern : uint8_t {
  Up, Down, Left, Right, Full, WhiteUp, WhiteDown, WhiteLeft, WhiteRight, Count,
};

inline const char *lightPatternName(LightPattern pattern) {
  static const char *const names[] = {
      "UP", "DOWN", "LEFT", "RIGHT", "FULL",
      "WHITE_UP", "WHITE_DOWN", "WHITE_LEFT", "WHITE_RIGHT",
  };
  return names[static_cast<uint8_t>(pattern)];
}
