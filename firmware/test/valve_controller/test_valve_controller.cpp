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
  bool sampleSent = false;
  uint32_t sampledAt = 0;

  Fixture() {
    valve.begin(state);
    state.setCo2(20000, true, true);
    expect(!state.valveOpen && valveLevel == LOW, "startup must close valve");
  }

  void update(uint32_t now) {
    clockMs = now;
    if (!sampleSent || now - sampledAt >= Config::Co2SampleIntervalMs) {
      state.setCo2(state.co2, state.co2Available, state.co2Valid);
      sampledAt = now;
      sampleSent = true;
    }
    valve.update(now, state);
    expect(state.valveOpen == (valveLevel == HIGH), "state must match GPIO");
  }
};

int main() {
  const uint32_t wait = Config::ValveObserveMs;
  {
    Fixture f;
    f.update(0);
    f.update(wait - 1);
    expect(!f.state.valveOpen, "wait before initial pulse");
    f.update(wait);
    expect(f.state.valveOpen, "start coarse pulse");
    f.state.co2 = 30000;
    f.update(wait + 499);
    expect(f.state.valveOpen, "concentration change must not shorten pulse");
    f.update(wait + 500);
    expect(!f.state.valveOpen, "concentration change must not delay closure");
  }
  {
    Fixture f;
    f.state.co2 = 45000;
    f.update(0);
    f.update(wait);
    expect(f.state.valveOpen, "start proportional pulse");
    f.state.co2 = 20000;
    f.update(wait + 134);
    expect(f.state.valveOpen, "pulse duration is latched at opening");
    f.update(wait + 135);
    expect(!f.state.valveOpen, "fill half of 5000 ppm gap with offset and 135 ms");
  }
  {
    Fixture f;
    f.update(0);
    f.update(wait);
    f.update(wait + 500);
    f.update(2 * wait + 499);
    expect(!f.state.valveOpen, "observe for full interval after closure");
    f.update(2 * wait + 500);
    expect(f.state.valveOpen, "repeat only after observation");
  }
  for (int stop = 0; stop < 4; ++stop) {
    Fixture f;
    f.update(0);
    f.update(wait);
    if (stop == 0) f.state.valveEnabled = false;
    if (stop == 1) f.state.co2Available = false;
    if (stop == 2) f.state.co2Valid = false;
    if (stop == 3) f.state.co2 = Config::Co2TargetPpm;
    f.update(wait + 1);
    expect(!f.state.valveOpen, "stop condition must close immediately");
    f.state.valveEnabled = true;
    f.state.setCo2(20000, true, true);
    f.update(2 * wait);
    expect(!f.state.valveOpen, "wait full interval after interruption");
    f.update(2 * wait + 1);
    expect(f.state.valveOpen, "resume after full interval");
  }
  {
    Fixture f;
    f.state.co2 = 49500;
    f.update(0);
    f.update(wait);
    expect(!f.state.valveOpen, "startup in hold band must not dose");
    f.state.co2 = 48900;
    f.update(wait + 5000);
    expect(f.state.valveOpen, "resume below 49000 with a fitting minimum pulse");
    f.update(wait + 5056);
    expect(f.state.valveOpen, "near-target dose must last 57 ms");
    f.update(wait + 5057);
    expect(!f.state.valveOpen, "near-target dose must close");
    f.state.co2 = 49700;
    f.update(wait + 10050);
    f.update(wait + 15050);
    f.update(2 * wait + 5100);
    expect(!f.state.valveOpen, "do not inject oversized minimum pulse into 300 ppm gap");
    f.state.co2 = 50000;
    f.update(2 * wait + 10050);
    f.state.co2 = 49000;
    f.update(3 * wait + 15050);
    expect(!f.state.valveOpen, "resume threshold itself stays in hold band");
    f.state.co2 = 48900;
    f.update(3 * wait + 20050);
    expect(f.state.valveOpen, "restart only below resume threshold");
  }
  {
    Fixture f;
    f.update(0);
    f.update(wait);
    f.update(wait + 500);
    f.state.co2 = 25000;
    f.update(wait + 5500);
    f.state.co2 = 26000;
    f.update(2 * wait + 500);
    expect(!f.state.valveOpen, "continue observing when CO2 is still rising");
    f.valve.update(2 * wait + 5499, f.state);
    expect(!f.state.valveOpen, "reusing old sample must not clear rising trend");
    f.update(2 * wait + 5500);
    expect(f.state.valveOpen, "allow next pulse after rise subsides");
  }
  {
    Fixture f;
    f.state.co2 = 45000;
    const uint32_t start = UINT32_MAX - 100;
    f.update(start);
    expect(f.state.valveOpen, "start pulse before rollover");
    f.update(start + uint32_t(134));
    expect(f.state.valveOpen, "keep pulse open across rollover");
    f.update(start + uint32_t(135));
    expect(!f.state.valveOpen, "close pulse across rollover");
    f.update(start + uint32_t(135) + Config::ValveObserveMs - 1);
    expect(!f.state.valveOpen, "observation interval survives rollover");
  }
  {
    // Ideal no-leak plant with a 60 s measurement delay. This verifies the
    // dosing sequence against its configured gain, not physical accuracy.
    Fixture f;
    uint32_t actual = 1000;
    uint32_t openedAt = 0;
    uint32_t closedAt = 0;
    uint32_t measurementAt = 0;
    unsigned pulses = 0;
    f.state.co2 = actual;
    for (uint32_t now = 0; now <= 2000000; ++now) {
      if (measurementAt != 0 && now >= measurementAt) {
        f.state.co2 = actual;
        measurementAt = 0;
      }
      const bool wasOpen = f.state.valveOpen;
      f.update(now);
      if (!wasOpen && f.state.valveOpen) {
        if (pulses != 0) {
          expect(now - closedAt >= Config::ValveObserveMs, "no overlapping delayed doses");
        }
        openedAt = now;
        ++pulses;
      }
      if (wasOpen && !f.state.valveOpen) {
        closedAt = now;
        actual += (now - openedAt - Config::ValveDoseOffsetMs) * Config::ValveGainPpmPerMs;
        expect(actual <= Config::Co2TargetPpm, "ideal no-leak plant must not overshoot");
        measurementAt = now + 60000;
      }
    }
    expect(pulses > 1, "closed-loop test must exercise multiple doses");
    expect(actual >= Config::Co2ResumePpm && actual <= Config::Co2TargetPpm,
           "ideal no-leak plant must reach target band");
    expect(!f.state.valveOpen, "ideal no-leak plant must hold without further doses");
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
    test.update(40099, f.state);
    expect(f.state.valveOpen, "test pulse must last 100 ms");
    test.update(40100, f.state);
    expect(!f.state.valveOpen && valveLevel == LOW, "test pulse must close");
    Serial.input = "p";
    test.update(50000, f.state);
    expect(!f.state.valveOpen, "test must reject a second pulse");
  }
  {
    Fixture f;
    Co2PulseTest test;
    test.begin(f.state);
    Serial.input = "s";
    test.update(10000, f.state);
    expect(f.state.valveOpen, "short test pulse must start");
    test.update(10049, f.state);
    expect(f.state.valveOpen, "short test pulse must last 50 ms");
    test.update(10050, f.state);
    expect(!f.state.valveOpen, "short test pulse must close");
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

  std::cout << "PASS: CO2 dosing, observation, hysteresis, stops, rollover, delayed no-leak model, pulse tests\n";
}
