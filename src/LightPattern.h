#pragma once
#include <stdint.h>

enum class LightPattern : uint8_t { Up, Down, Left, Right, Full };

inline const char *lightPatternName(LightPattern pattern) {
  static const char *const names[] = {"UP", "DOWN", "LEFT", "RIGHT", "FULL"};
  return names[static_cast<uint8_t>(pattern)];
}
