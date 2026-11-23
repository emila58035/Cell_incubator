#pragma once

#include <cstddef>
#include <cstdint>
#include <cstring>
#include <vector>

class Preferences {
 public:
  bool begin(const char *, bool) { return true; }
  void end() {}
  size_t getBytesLength(const char *) const { return data.size(); }
  size_t getBytes(const char *, void *destination, size_t size) const {
    if (size != data.size()) return 0;
    std::memcpy(destination, data.data(), size);
    return size;
  }
  size_t putBytes(const char *, const void *source, size_t size) {
    const auto *bytes = static_cast<const uint8_t *>(source);
    data.assign(bytes, bytes + size);
    return size;
  }

  static std::vector<uint8_t> data;
};
