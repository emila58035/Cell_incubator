#include "TelemetryClient.h"

#include "esp_heap_caps.h"
#include "esp_memory_utils.h"
#include "Config.h"

namespace {
const char *jsonBool(bool value) { return value ? "true" : "false"; }

// JSON has no NaN literal. Printing "nan" - what printf produces for a NaN -
// makes the whole body unparseable, so the server would reject the entire
// sample. It would reject exactly the sample that reports a sensor fault, which
// is the case the sensor_fault alert exists for. Send null instead and let the
// matching *_ok flag carry the meaning. SystemState holds NaN whenever
// invalidateClimate() runs.
void jsonFloat(char *out, size_t size, float value, int decimals) {
  if (isnan(value)) {
    snprintf(out, size, "null");
    return;
  }
  snprintf(out, size, "%.*f", decimals, (double)value);
}

constexpr size_t ControlStateJsonBytes = 320;

void formatControlState(const TelemetrySample &sample, char (&out)[ControlStateJsonBytes]) {
  char setpointText[16];
  char captureRun[40] = "null";
  if (sample.captureLightRun[0]) {
    snprintf(captureRun, sizeof(captureRun), "\"%s\"", sample.captureLightRun);
  }
  jsonFloat(setpointText, sizeof(setpointText), sample.setpoint, 2);
  snprintf(out, sizeof(out),
           "\"target_temperature\":%s,\"heater_on\":%s,\"heater_pwm\":%lu,"
           "\"light\":%s,\"light_pct\":%u,\"light_set_pct\":%u,\"light_pattern\":\"%s\","
           "\"fan\":%s,\"fan_pct\":%u,\"valve_enabled\":%s,\"valve\":%s,"
           "\"capture_light_run_id\":%s",
           setpointText, jsonBool(sample.flags & TelemetryHeatingEnabled),
           (unsigned long)sample.heaterDuty,
           jsonBool(sample.flags & TelemetryLightEnabled),
           (unsigned)sample.lightBrightness,
           (unsigned)sample.lightSetBrightness,
           lightPatternName(static_cast<LightPattern>(sample.lightPattern)),
           jsonBool(sample.flags & TelemetryFanEnabled), (unsigned)sample.fanPower,
           jsonBool(sample.flags & TelemetryValveEnabled), jsonBool(sample.valveOpen), captureRun);
}

bool jsonString(const char *json, const char *key, char *out, size_t size) {
  char marker[40];
  snprintf(marker, sizeof(marker), "\"%s\":\"", key);
  const char *start = strstr(json, marker);
  if (start == nullptr) return false;
  start += strlen(marker);
  const char *end = strchr(start, '"');
  if (end == nullptr || end == start || (size_t)(end - start) >= size) return false;
  memcpy(out, start, end - start);
  out[end - start] = '\0';
  return true;
}

bool jsonBoolValue(const char *json, const char *key, bool &value) {
  char marker[40];
  snprintf(marker, sizeof(marker), "\"%s\":", key);
  const char *start = strstr(json, marker);
  if (start == nullptr) return false;
  start += strlen(marker);
  if (strncmp(start, "true", 4) == 0) { value = true; return true; }
  if (strncmp(start, "false", 5) == 0) { value = false; return true; }
  return false;
}

bool jsonNumber(const char *json, const char *key, float &value) {
  char marker[40];
  snprintf(marker, sizeof(marker), "\"%s\":", key);
  const char *start = strstr(json, marker);
  if (start == nullptr) return false;
  start += strlen(marker);
  char *end = nullptr;
  value = strtof(start, &end);
  return end != start;
}

bool readLightPattern(const char *json, LightPattern &pattern) {
  char name[12];
  if (!jsonString(json, "pattern", name, sizeof(name))) return false;
  for (uint8_t index = 0; index < static_cast<uint8_t>(LightPattern::Count); ++index) {
    const auto candidate = static_cast<LightPattern>(index);
    if (strcmp(name, lightPatternName(candidate)) == 0) {
      pattern = candidate;
      return true;
    }
  }
  return false;
}
}  // namespace

void TelemetryClient::begin() {
  wifi_.begin();
  xTaskCreateStaticPinnedToCore(taskEntry, "netTask",
                                NetworkConfig::NetTaskStackBytes, this,
                                NetworkConfig::NetTaskPriority, taskStack_,
                                &taskTcb_, NetworkConfig::NetTaskCore);
}

void TelemetryClient::taskEntry(void *arg) {
  static_cast<TelemetryClient *>(arg)->taskLoop();
}

void TelemetryClient::websocketEvent(void *handler_args, esp_event_base_t,
                                     int32_t event_id, void *event_data) {
  auto *client = static_cast<TelemetryClient *>(handler_args);
  client->handleWebsocketEvent(event_id,
      static_cast<esp_websocket_event_data_t *>(event_data));
}

void TelemetryClient::taskLoop() {
  Serial.printf("[NET] netTask on core %d, stack %u B at %p (internal=%d)\n",
                (int)xPortGetCoreID(), (unsigned)NetworkConfig::NetTaskStackBytes,
                (void *)taskStack_, (int)esp_ptr_internal(taskStack_));

  uint32_t nextReportMs = 0;
  for (;;) {
    // Yielding every iteration is mandatory: the task watchdog only polls the
    // core 0 idle task and is configured to panic after 5 s. A task that spins
    // on core 0 would starve idle0 and reset the board.
    vTaskDelay(pdMS_TO_TICKS(NetworkConfig::NetTaskPollMs));

    const uint32_t now = millis();
    wifi_.step(now);
    linkUp_ = wifi_.linkUp();
    rssi_ = wifi_.rssi();

    if (!linkUp_) {
#if SENSOR_SIMULATION
      // Development aid: still build and print the payload, so the contract can
      // be checked with no access point and no credentials. Throttled to the
      // report interval on purpose - printing on every 20 ms iteration floods
      // the log and keeps the task inside the UART for ~37 ms per line, which
      // distorts exactly the timing this task is supposed to keep quiet.
      if ((int32_t)(now - nextReportMs) >= 0) {
        nextReportMs = now + NetworkConfig::ReportIntervalMs;
        printBodyOnly();
      }
#endif
      continue;
    }
    if (strlen(NetworkConfig::WebSocketUrl) == 0) {
      if ((int32_t)(now - nextReportMs) >= 0) {
        nextReportMs = now + NetworkConfig::ReportIntervalMs;
        reportOnce(now);
      }
      continue;
    }
    if (websocket_ == nullptr && strlen(NetworkConfig::WebSocketUrl) > 0) {
      snprintf(authorization_, sizeof(authorization_),
               "Authorization: Bearer %s\r\n", NetworkConfig::DeviceToken);
      esp_websocket_client_config_t config = {};
      config.uri = NetworkConfig::WebSocketUrl;
      config.cert_pem = NetworkConfig::ServerCaCertPem;
      config.headers = authorization_;
      config.user_context = this;
      config.task_stack = 8192;
      config.buffer_size = 2048;
      config.ping_interval_sec = 15;
      config.disable_auto_reconnect = false;
      websocket_ = esp_websocket_client_init(&config);
      if (websocket_ != nullptr) {
        esp_websocket_register_events(websocket_, WEBSOCKET_EVENT_ANY,
                                      websocketEvent, this);
        esp_websocket_client_start(websocket_);
      }
    }
    if (websocket_ == nullptr || !esp_websocket_client_is_connected(websocket_)) {
      continue;
    }
    sendPendingAck();
    if ((int32_t)(now - nextReportMs) >= 0) {
      nextReportMs = now + NetworkConfig::ReportIntervalMs;
      sendTelemetry(now);
    }
    if (now - lastHeartbeatMs_ >= 15000) {
      lastHeartbeatMs_ = now;
      sendHeartbeat(now);
    }
  }
}

void TelemetryClient::update(uint32_t now, const SystemState &state,
                            bool commandProcessed) {
  publish(now, state);
  if (!commandProcessed) return;
  portENTER_CRITICAL(&commandMux_);
  ackPending_ = true;
  portEXIT_CRITICAL(&commandMux_);
}

void TelemetryClient::publish(uint32_t now, const SystemState &state) {
  portENTER_CRITICAL(&mux_);
  sample_.temperature = state.temperature;
  sample_.humidity = state.humidity;
  sample_.setpoint = (float)state.setpoint;
  sample_.co2 = state.co2;
  sample_.heaterDuty = state.heaterDuty;
  sample_.uptimeS = now / 1000u;
  sample_.lightBrightness = state.effectiveLightBrightness();
  sample_.lightSetBrightness = state.lightBrightness;
  sample_.lightPattern = static_cast<uint8_t>(state.effectiveLightPattern());
  memcpy(sample_.captureLightRun, state.captureLightRun, sizeof(sample_.captureLightRun));
  sample_.fanPower = state.fanEnabled ? state.fanPower : 0;
  sample_.valveOpen = state.valveOpen;

  uint8_t flags = 0;
  if (state.temperatureValid) {
    flags |= TelemetryTemperatureValid;
  }
  if (state.humidityValid) {
    flags |= TelemetryHumidityValid;
  }
  if (state.co2Available) {
    flags |= TelemetryCo2Available;
  }
  if (state.co2Valid) {
    flags |= TelemetryCo2Valid;
  }
  if (state.heatingEnabled) {
    flags |= TelemetryHeatingEnabled;
  }
  if (state.effectiveLightEnabled()) {
    flags |= TelemetryLightEnabled;
  }
  if (state.fanEnabled) {
    flags |= TelemetryFanEnabled;
  }
  if (state.valveEnabled) {
    flags |= TelemetryValveEnabled;
  }
  sample_.flags = flags;
  portEXIT_CRITICAL(&mux_);
}

TelemetrySample TelemetryClient::takeSnapshot() {
  TelemetrySample copy;
  portENTER_CRITICAL(&mux_);
  copy = sample_;
  portEXIT_CRITICAL(&mux_);
  return copy;
}

TelemetryDiagnostics TelemetryClient::gatherDiagnostics() const {
  TelemetryDiagnostics diagnostics;
  diagnostics.heapFree = (uint32_t)ESP.getFreeHeap();
  diagnostics.heapMin = (uint32_t)ESP.getMinFreeHeap();
  diagnostics.heapInt =
      (uint32_t)heap_caps_get_free_size(MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT);
  diagnostics.rssi = rssi_;
  return diagnostics;
}

void TelemetryClient::reportOnce(uint32_t now) {
  if (strlen(NetworkConfig::ServerCaCertPem) == 0) {
    if (!reportedMissingCa_) {
      reportedMissingCa_ = true;
      Serial.println(
          "[NET] No CA certificate configured (src/ServerCaCert.h missing?); "
          "reports are suppressed");
    }
    return;
  }
  if (strlen(NetworkConfig::DeviceId) == 0 ||
      strlen(NetworkConfig::DeviceToken) == 0) {
    if (!reportedMissingCa_) {
      reportedMissingCa_ = true;
      Serial.println("[NET] Device id or token missing; reports are suppressed");
    }
    return;
  }

  const size_t heapInt =
      heap_caps_get_free_size(MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT);
  if (heapInt < NetworkConfig::MinInternalHeapBytes) {
    Serial.printf("[NET] Skipping report: internal heap %u B < %u B\n",
                  (unsigned)heapInt, (unsigned)NetworkConfig::MinInternalHeapBytes);
    return;
  }

  const TelemetrySample sample = takeSnapshot();

  TelemetryDiagnostics diagnostics = gatherDiagnostics();

  int length = 0;
  if (!buildBody(sample, diagnostics, body_, sizeof(body_), length)) {
    Serial.println("[NET] Payload buffer too small; report dropped");
    return;
  }
#if SENSOR_SIMULATION
  Serial.printf("[SIM] body: %s\n", body_);
#endif

  const int code = postBody(body_, length);
  httpCode_ = (int16_t)code;
#if SENSOR_SIMULATION
  Serial.printf("[SIM] report -> HTTP %d\n", code);
#endif
  if (code == 204) {
    cloudOk_ = true;
    lastSuccessMs_ = now;
  } else {
    cloudOk_ = false;
    Serial.printf("[NET] Report failed with %d\n", code);
  }
}

#if SENSOR_SIMULATION
void TelemetryClient::printBodyOnly() {
  const TelemetrySample sample = takeSnapshot();
  const TelemetryDiagnostics diagnostics = gatherDiagnostics();
  int length = 0;
  if (!buildBody(sample, diagnostics, body_, sizeof(body_), length)) {
    Serial.println("[SIM] Payload buffer too small");
    return;
  }
  Serial.printf("[SIM] body (no link): %s\n", body_);
}
#endif

bool TelemetryClient::buildBody(const TelemetrySample &sample,
                                const TelemetryDiagnostics &diagnostics,
                                char *out, size_t size, int &length) {
  char temperatureText[16];
  char humidityText[16];
  char controls[ControlStateJsonBytes];
  jsonFloat(temperatureText, sizeof(temperatureText), sample.temperature, 2);
  jsonFloat(humidityText, sizeof(humidityText), sample.humidity, 2);
  formatControlState(sample, controls);

  const int written = snprintf(
      out, size,
      "{\"device_id\":\"%s\",\"uptime_s\":%lu,\"firmware_version\":\"%s\","
      "\"temperature\":%s,\"temperature_ok\":%s,"
      "\"humidity\":%s,\"humidity_ok\":%s,"
      "\"co2\":%lu,\"co2_ok\":%s,\"co2_available\":%s,"
      "%s,"
      "\"rssi\":%d,"
      "\"heap_free\":%lu,\"heap_min\":%lu,\"heap_int\":%lu}",
      NetworkConfig::DeviceId, (unsigned long)sample.uptimeS,
      NetworkConfig::FirmwareVersion, temperatureText,
      jsonBool(sample.flags & TelemetryTemperatureValid),
      humidityText, jsonBool(sample.flags & TelemetryHumidityValid),
      (unsigned long)sample.co2, jsonBool(sample.flags & TelemetryCo2Valid),
      jsonBool(sample.flags & TelemetryCo2Available),
      controls, (int)diagnostics.rssi,
      (unsigned long)diagnostics.heapFree, (unsigned long)diagnostics.heapMin,
      (unsigned long)diagnostics.heapInt);

  if (written < 0 || (size_t)written >= size) {
    return false;
  }
  length = written;
  return true;
}

int TelemetryClient::postBody(const char *body, int length) {
  if (http_.connected()) {
    http_.end();
  }

  tls_.setCACert(NetworkConfig::ServerCaCertPem);
  // HTTPClient::setTimeout() does not reach the handshake, and this setter is
  // in seconds.
  tls_.setHandshakeTimeout(NetworkConfig::HandshakeTimeoutSeconds);
  http_.setConnectTimeout(NetworkConfig::ConnectTimeoutMs);
  http_.setTimeout(NetworkConfig::ResponseTimeoutMs);
  http_.setReuse(false);

  if (!http_.begin(tls_, NetworkConfig::ServerUrl)) {
    Serial.printf("[NET] Cannot parse server url \"%s\"\n",
                  NetworkConfig::ServerUrl);
    return -1;
  }

  snprintf(authorization_, sizeof(authorization_), "Bearer %s",
           NetworkConfig::DeviceToken);
  http_.addHeader("Content-Type", "application/json");
  http_.addHeader("Authorization", authorization_);

  const int code = http_.POST((uint8_t *)body, (size_t)length);
  // Releases the TLS session and its buffers instead of holding ~32 KB of
  // internal heap for the whole reporting interval.
  http_.end();
  return code;
}

void TelemetryClient::sendTelemetry(uint32_t now) {
  const TelemetrySample sample = takeSnapshot();
  const TelemetryDiagnostics diagnostics = gatherDiagnostics();
  int length = 0;
  if (!buildBody(sample, diagnostics, body_, sizeof(body_), length)) return;
  // The existing formatter already handles NaN correctly; use it as the source
  // of the JSON payload and only add the WebSocket message type.
  const char *bodyStart = body_;
  char wrapped[NetworkConfig::MaxBodyBytes + 16];
  snprintf(wrapped, sizeof(wrapped), "{\"type\":\"telemetry\",%s", bodyStart + 1);
  esp_websocket_client_send_text(websocket_, wrapped, strlen(wrapped),
                                 pdMS_TO_TICKS(1000));
  (void)now;
}

void TelemetryClient::sendHeartbeat(uint32_t now) {
  char message[96];
  const int length = snprintf(message, sizeof(message),
                              "{\"type\":\"heartbeat\",\"uptime_s\":%lu}",
                              (unsigned long)(now / 1000u));
  esp_websocket_client_send_text(websocket_, message, length,
                                 pdMS_TO_TICKS(1000));
}

void TelemetryClient::handleWebsocketEvent(
    int32_t eventId, esp_websocket_event_data_t *event) {
  if (eventId == WEBSOCKET_EVENT_CONNECTED) {
    linkUp_ = true;
    cloudOk_ = true;
    char hello[224];
    snprintf(hello, sizeof(hello),
             "{\"type\":\"hello\",\"device_id\":\"%s\",\"firmware_version\":\"%s\","
             "\"uptime_s\":%lu,\"capture_light\":true,\"light_controls_v2\":true}", NetworkConfig::DeviceId,
             NetworkConfig::FirmwareVersion, (unsigned long)(millis() / 1000u));
    esp_websocket_client_send_text(websocket_, hello, strlen(hello),
                                   pdMS_TO_TICKS(1000));
    return;
  }
  if (eventId == WEBSOCKET_EVENT_DISCONNECTED ||
      eventId == WEBSOCKET_EVENT_ERROR) {
    linkUp_ = false;
    cloudOk_ = false;
    return;
  }
  if (eventId != WEBSOCKET_EVENT_DATA || event == nullptr ||
      event->data_ptr == nullptr || event->payload_offset != 0) return;
  char json[1024];
  const int length = min(event->data_len, (int)sizeof(json) - 1);
  memcpy(json, event->data_ptr, length);
  json[length] = '\0';
  if (strstr(json, "\"type\":\"command\"") == nullptr) return;
  PendingCommand command;
  if (!jsonString(json, "command_id", command.id, sizeof(command.id))) return;
  char commandName[32];
  if (!jsonString(json, "command", commandName, sizeof(commandName))) return;
  if (strcmp(commandName, "set_temperature") == 0) {
    float value;
    if (!jsonNumber(json, "value", value) || value < 10.0f || value > 100.0f) return;
    command.type = CommandSetTemperature;
    command.temperature = value;
  } else if (strcmp(commandName, "set_heater") == 0) {
    command.type = CommandSetHeater;
    if (!jsonBoolValue(json, "enabled", command.enabled)) return;
  } else if (strcmp(commandName, "set_light") == 0) {
    command.type = CommandSetLight;
    if (!jsonBoolValue(json, "enabled", command.enabled)) return;
    float brightness;
    command.brightness = command.enabled ? 100 : 0;
    if (jsonNumber(json, "brightness", brightness)) {
      if (brightness < 0 || brightness > 100) return;
      command.brightness = (uint8_t)brightness;
    }
  } else if (strcmp(commandName, "set_light_pattern") == 0) {
    if (!readLightPattern(json, command.lightPattern)) return;
    command.type = CommandSetLightPattern;
  } else if (strcmp(commandName, "set_light_brightness") == 0) {
    float value;
    if (!jsonNumber(json, "value", value) || !(value >= Config::LightBrightnessStep && value <= 100) ||
        fmodf(value, Config::LightBrightnessStep) != 0) return;
    command.brightness = static_cast<uint8_t>(value);
    command.type = CommandSetLightBrightness;
  } else if (strcmp(commandName, "capture_light") == 0) {
    char action[8];
    if (!jsonString(json, "action", action, sizeof(action)) ||
        !jsonString(json, "run_id", command.captureRun, sizeof(command.captureRun)) ||
        strlen(command.captureRun) != 36 ||
        strspn(command.captureRun, "0123456789abcdef-") != 36) return;
    if (strcmp(action, "end") == 0) {
      command.type = CommandEndCaptureLight;
    } else {
      if (strcmp(action, "begin") == 0) command.type = CommandBeginCaptureLight;
      else if (strcmp(action, "step") == 0) command.type = CommandStepCaptureLight;
      else return;
      float lease;
      if (!jsonNumber(json, "lease_s", lease) || !(lease >= 1 && lease <= 3600) ||
          !readLightPattern(json, command.lightPattern)) return;
      command.leaseMs = static_cast<uint32_t>(lease * 1000);
    }
  } else if (strcmp(commandName, "set_fan") == 0) {
    command.type = CommandSetFan;
    if (!jsonBoolValue(json, "enabled", command.enabled)) return;
    command.fanPower = command.enabled ? 100 : 0;
    float power;
    if (jsonNumber(json, "power", power)) {
      if (!isfinite(power) || power < 0 || power > 100 || floorf(power) != power) return;
      command.fanPower = (uint8_t)power;
    }
  } else if (strcmp(commandName, "set_valve_enabled") == 0) {
    command.type = CommandSetValve;
    if (!jsonBoolValue(json, "enabled", command.enabled)) return;
  } else {
    return;
  }
  portENTER_CRITICAL(&commandMux_);
  const bool duplicate = strcmp(command.id, lastCommandId_) == 0 ||
                         (commandPending_ && strcmp(command.id, pendingCommand_.id) == 0);
  const bool busy = commandPending_ && !duplicate;
  if (!commandPending_ && !duplicate) {
    pendingCommand_ = command;
    commandPending_ = true;
  }
  portEXIT_CRITICAL(&commandMux_);
  if (busy) {
    char message[160];
    const int length = snprintf(message, sizeof(message),
                                "{\"type\":\"command_ack\",\"command_id\":\"%s\","
                                "\"status\":\"rejected\",\"reason\":\"busy\"}", command.id);
    esp_websocket_client_send_text(websocket_, message, length, pdMS_TO_TICKS(1000));
  }
}

bool TelemetryClient::applyPendingCommand(SystemState &state) {
  PendingCommand command;
  portENTER_CRITICAL(&commandMux_);
  if (!commandPending_ || ackPending_) {
    portEXIT_CRITICAL(&commandMux_);
    return false;
  }
  command = pendingCommand_;
  commandPending_ = false;
  memcpy(lastCommandId_, command.id, sizeof(lastCommandId_));
  portEXIT_CRITICAL(&commandMux_);
  commandRejection_ = nullptr;
  const bool owned = strcmp(state.captureLightRun, command.captureRun) == 0;
  const bool leased = state.captureLightActive();
  if (leased && (command.type == CommandSetLight || command.type == CommandSetLightPattern ||
                 command.type == CommandSetLightBrightness)) {
    commandRejection_ = "capture_light_busy";
    return true;
  }
  switch (command.type) {
    case CommandSetTemperature:
      state.setpoint = constrain((double)command.temperature,
                                 Config::MinimumSetpoint, Config::MaximumSetpoint);
      break;
    case CommandSetHeater:
      state.heatingEnabled = command.enabled;
      break;
    case CommandSetLight:
      state.lightEnabled = command.enabled && command.brightness > 0;
      break;
    case CommandSetLightPattern:
      state.lightPattern = command.lightPattern;
      break;
    case CommandSetLightBrightness:
      state.lightBrightness = command.brightness;
      break;
    case CommandSetFan:
      state.fanPower = command.enabled ? command.fanPower : 0;
      state.fanEnabled = state.fanPower > 0;
      break;
    case CommandSetValve:
      state.valveEnabled = command.enabled;
      break;
    case CommandBeginCaptureLight:
    case CommandStepCaptureLight:
      if (leased && !owned) commandRejection_ = "capture_light_busy";
      else if (command.type == CommandStepCaptureLight && !leased) commandRejection_ = "capture_light_expired";
      else {
        if (!leased) state.captureLightBrightness = state.lightBrightness;
        memcpy(state.captureLightRun, command.captureRun, sizeof(state.captureLightRun));
        state.captureLightUntil = millis() + command.leaseMs;
        state.captureLightPattern = command.lightPattern;
        state.markDisplayDirty();
      }
      return true;
    case CommandEndCaptureLight:
      if (leased && !owned) commandRejection_ = "capture_light_busy";
      else {
        state.captureLightRun[0] = '\0';
        state.markDisplayDirty();
      }
      return true;
    case CommandNone:
      return false;
  }
  state.settingsDirty = true;
  state.settingsSaveRequested = true;
  state.settingsSaveFailed = false;
  state.markDisplayDirty();
  return true;
}

void TelemetryClient::sendPendingAck() {
  char id[40];
  portENTER_CRITICAL(&commandMux_);
  if (!ackPending_) {
    portEXIT_CRITICAL(&commandMux_);
    return;
  }
  memcpy(id, lastCommandId_, sizeof(id));
  const char *reason = commandRejection_;
  portEXIT_CRITICAL(&commandMux_);
  char controls[ControlStateJsonBytes];
  formatControlState(takeSnapshot(), controls);
  char message[448];
  const int length = reason ? snprintf(message, sizeof(message),
      "{\"type\":\"command_ack\",\"command_id\":\"%s\",\"status\":\"rejected\",\"reason\":\"%s\"}", id, reason)
      : snprintf(message, sizeof(message),
      "{\"type\":\"command_ack\",\"command_id\":\"%s\",\"status\":\"applied\",\"control_state\":{%s}}", id, controls);
  if (esp_websocket_client_send_text(websocket_, message, length,
                                     pdMS_TO_TICKS(1000)) == length) {
    portENTER_CRITICAL(&commandMux_);
    ackPending_ = false;
    portEXIT_CRITICAL(&commandMux_);
  }
}
