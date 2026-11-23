#include <cassert>
#include <cstring>

#include "SystemState.h"

int main() {
  SystemState state;
  state.lightPattern = LightPattern::Full;
  state.lightBrightness = 40;
  std::strcpy(state.captureLightRun, "00000000-0000-0000-0000-000000000000");
  state.captureLightPattern = LightPattern::Right;
  state.captureLightBrightness = state.lightBrightness;
  state.captureLightUntil = 10;

  state.expireCaptureLight(UINT32_MAX);
  assert(state.captureLightActive());
  assert(state.effectiveLightEnabled());
  assert(state.effectiveLightBrightness() == 40);
  assert(state.effectiveLightPattern() == LightPattern::Right);
  assert(!state.lightEnabled);
  assert(state.lightPattern == LightPattern::Full);

  state.displayDirty = false;
  state.expireCaptureLight(10);
  assert(!state.captureLightActive());
  assert(!state.effectiveLightEnabled());
  assert(state.effectiveLightBrightness() == 0 && state.lightBrightness == 40);
  assert(state.effectiveLightPattern() == LightPattern::Full);
  assert(state.displayDirty);

  state.lightEnabled = true;
  state.lightPattern = LightPattern::Left;
  std::strcpy(state.captureLightRun, "00000000-0000-0000-0000-000000000001");
  state.captureLightUntil = 100;
  state.expireCaptureLight(101);
  assert(state.effectiveLightEnabled());
  assert(state.effectiveLightPattern() == LightPattern::Left);
}
