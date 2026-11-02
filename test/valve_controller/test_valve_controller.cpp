// Host regression test: compile with g++, using stubs/ and src/ as include paths,
// and link src/ValveController.cpp and src/SystemState.cpp.
#include <cstdlib>
#include <iostream>

#include "Config.h"
#include "Co2PulseTest.h"
#include "ValveController.h"

TestSerial Serial;
static uint32_t clockMs = 0;
static int valveLevel = LOW;

uint32_t millis() { return clockMs; }
void pinMode(int, int) {}
void digitalWrite(int pin, int value) {
  if (pin == Config::ValvePin) {
    valveLevel = value;
  }
}

static void expect(bool condition, const char *message) {
  if (!condition) {
    std::cerr << "FAIL: " << message << '\n';
    std::exit(1);
  }
}

struct Fixture {
  SystemState state;
  ValveController valve;

  Fixture() {
    valve.begin(state);
    state.setCo2(20000, true, true);
    expect(!state.valveOpen && valveLevel == LOW, "startup must close valve");
  }

  void update(uint32_t now) {
    clockMs = now;
    valve.update(now, state);
    expect(state.valveOpen == (valveLevel == HIGH), "state must match GPIO");
  }
};

int main() {
  {
    Fixture f;
    f.update(9999);
    expect(!f.state.valveOpen, "wait before first low-band pulse");
    f.update(10000);
    expect(f.state.valveOpen, "start low-band pulse");
    f.state.co2 = 30000;
    f.update(10999);
    expect(f.state.valveOpen, "rising concentration must not shorten latched pulse");
    f.update(11000);
    expect(!f.state.valveOpen, "rising concentration must not delay closure");
    f.update(30999);
    expect(!f.state.valveOpen, "interval must start at closure");
    f.update(31000);
    expect(f.state.valveOpen, "start next middle-band pulse");
    f.state.co2 = 20000;
    f.update(31500);
    expect(!f.state.valveOpen, "falling concentration must not extend short pulse");
  }

  // Each stop condition must close an active pulse before its timer expires.
  for (int stop = 0; stop < 4; ++stop) {
    Fixture f;
    f.update(10000);
    if (stop == 0) f.state.valveEnabled = false;
    if (stop == 1) f.state.co2Available = false;
    if (stop == 2) f.state.co2Valid = false;
    if (stop == 3) f.state.co2 = Config::ValveCO2threshold3;
    f.update(10001);
    expect(!f.state.valveOpen, "stop condition must close immediately");
    f.state.valveEnabled = true;
    f.state.setCo2(20000, true, true);
    f.update(20000);
    expect(!f.state.valveOpen, "wait a full interval after stop condition");
    f.update(20001);
    expect(f.state.valveOpen, "resume after full interval");
  }

  {
    Fixture f;
    f.state.co2 = 40000;
    const uint32_t start = UINT32_MAX - 100;
    f.update(start);
    expect(f.state.valveOpen, "start upper-band pulse before clock rollover");
    f.update(start + uint32_t(499));
    expect(f.state.valveOpen, "keep short pulse open across clock rollover");
    f.update(start + uint32_t(500));
    expect(!f.state.valveOpen, "close short pulse across clock rollover");
  }

  {
    Fixture f;
    Co2PulseTest test;
    test.begin(f.state);
    test.update(30000, f.state);
    expect(!f.state.valveOpen && !f.state.valveEnabled, "test must not auto-inject");
    f.state.co2Valid = false;
    Serial.input = "p";
    test.update(30001, f.state);
    expect(!f.state.valveOpen, "test must reject invalid readings");
    f.state.co2Valid = true;
    Serial.input = "p";
    test.update(40000, f.state);
    expect(f.state.valveOpen && valveLevel == HIGH, "test pulse needs command");
    test.update(40499, f.state);
    expect(f.state.valveOpen, "test pulse must last 500 ms");
    test.update(40500, f.state);
    expect(!f.state.valveOpen && valveLevel == LOW, "test pulse must close");
    Serial.input = "p";
    test.update(50000, f.state);
    expect(!f.state.valveOpen, "test must reject a second pulse");
  }
  {
    Fixture f;
    Co2PulseTest test;
    test.begin(f.state);
    Serial.input = "p";
    test.update(10000, f.state);
    Serial.input = "x";
    test.update(10001, f.state);
    expect(!f.state.valveOpen && valveLevel == LOW, "test abort must close valve");
    Serial.input = "p";
    test.update(20000, f.state);
    expect(!f.state.valveOpen, "abort must not rearm the test");
  }

  std::cout << "PASS: valve timing, band changes, stops, rollover, single-pulse test\n";
}
