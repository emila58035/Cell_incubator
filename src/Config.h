#include <stdint.h>
#pragma once

#include <Arduino.h>

namespace Config {
constexpr uint32_t DebugBaudRate = 115200;

constexpr int AhtSdaPin = 1;
constexpr int AhtSclPin = 2;
constexpr uint8_t AhtAddress = 0x38;
constexpr uint32_t AhtSampleIntervalMs = 1000;
constexpr uint32_t AhtReconnectIntervalMs = 5000;
constexpr float AhtMaximumTemperatureStepCelsius = 1.0f;

constexpr int Sht40SdaPin = 1;
constexpr int Sht40SclPin = 2;
constexpr uint8_t Sht40Address = 0x44;
// Match the existing climate sampling and PID cadence.
constexpr uint32_t Sht40SampleIntervalMs = AhtSampleIntervalMs;
constexpr uint32_t Sht40ReconnectIntervalMs = AhtReconnectIntervalMs;
constexpr float Sht40MaximumTemperatureStepCelsius =
    AhtMaximumTemperatureStepCelsius;

constexpr int HeaterPwmPin = 3;
constexpr uint32_t HeaterPwmFrequency = 2000;
constexpr uint8_t HeaterPwmResolution = 8;
constexpr uint32_t HeaterPwmMaximum = 255;
constexpr bool HeaterPwmActiveLow = false;

constexpr int LightPwmPin = 38;
constexpr uint32_t LightPwmFrequency = 1000;
constexpr uint8_t LightPwmResolution = 8;
constexpr uint32_t LightPwmMaximum = 255;
constexpr bool LightPwmActiveLow = false;
constexpr uint8_t LightBrightnessStep = 5;

constexpr int FanOutputPin = 47;
constexpr bool FanOutputActiveLow = false;
constexpr uint32_t FanPwmFrequency = 25000;
constexpr uint8_t FanPwmResolution = 8;
constexpr uint32_t FanPwmMaximum = 255;
constexpr uint8_t FanPowerStep = 5;

constexpr int S8RxPin = 5;
constexpr int S8TxPin = 4;
constexpr uint8_t S8UartPort = 1;
constexpr uint32_t S8BaudRate = 9600;
constexpr uint32_t Co2ResponseTimeoutMs = 500;
constexpr uint32_t Co2SampleIntervalMs = 5000;
constexpr uint32_t Co2ReconnectIntervalMs = 10000;
constexpr uint8_t Co2MaximumConsecutiveErrors = 3;
// Preserves the scaling used by the source project. Set to 1 for direct S8 ppm.
constexpr uint8_t Co2ScaleFactor = 10;

constexpr int TftRESPin = 18;
constexpr int TftBacklightPin = 15;
constexpr int EncoderAPin = 41;
constexpr int EncoderBPin = 42;
constexpr int EncoderPushPin = 45;
constexpr int KOPIN  = 46;
constexpr uint32_t PushDebounceMs = 100;

constexpr double DefaultSetpoint = 37.0;
constexpr double MinimumSetpoint = 10.0;
constexpr double MaximumSetpoint = 100.0;
constexpr double EncoderTemperatureStep = 0.1;

constexpr double ConservativeKp = 10.0;
constexpr double ConservativeKi = 0.05;
constexpr double ConservativeKd = 0;
constexpr double AggressiveKp = 20.0;
constexpr double AggressiveKi = 0.0;
constexpr double AggressiveKd = 0.0;
constexpr double ConservativeBandCelsius = 5.0;

// Observation-only predictive controller model. The prediction is logged
// beside the existing PID output until its error is verified on the device.
constexpr double PredictiveAmbientCelsius = 26.0;
constexpr double PredictiveTimeConstantSeconds = 2427.0;
constexpr double PredictiveDelaySeconds = 74.0;
constexpr double PredictiveFullPwmRiseCelsius = 76.0;
constexpr double PredictiveFeedbackGainPwmPerCelsius = 12.0;
constexpr double PredictiveMaximumPwmStep = 3.0;
// Keep the predictive path observational until a device log validates it.
constexpr double PredictiveBlend = 0.2;
constexpr uint16_t PredictiveHorizonSeconds = 180;
constexpr uint16_t PredictiveHistorySeconds = 120;
constexpr uint32_t PredictiveLogIntervalMs = 1000;

constexpr int DisplayWidth = 320;
constexpr int DisplayHeight = 240;
constexpr int DynamicAreaX = 8;
constexpr int DynamicAreaY = 10;
constexpr int DynamicAreaWidth = 304;
constexpr int DynamicAreaHeight = 220;

constexpr int ValvePin = 48;
constexpr uint32_t Co2TargetPpm = 50000;
constexpr uint32_t Co2ResumePpm = 49000;
constexpr uint32_t ValveObserveMs = 60000;
constexpr uint32_t ValveMinimumPulseMs = 100;
constexpr uint32_t ValveMaximumPulseMs = 500;
// Initial dosing estimate, not a calibrated gain at 5% CO2. No leak model.
constexpr uint32_t ValveGainPpmPerMs = 10;
// Initial empirical pulse-to-dose offset; not measured mechanical valve delay.
constexpr uint32_t ValveDoseOffsetMs = 35;
constexpr uint32_t Co2RisingStepPpm = 100;

}
