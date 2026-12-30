#pragma once

#include <cstdint>

// When the microphone looks for a stronger access point of its network: once the signal has been weak for 30 s, and at most every 5 minutes.
namespace roam {
constexpr int8_t weakDbm = -67;  // at or below this
constexpr uint32_t weakForMs = 30000, everyMs = 5 * 60 * 1000, askEveryMs = 100;

class Watch {
 public:
  // Whether it is time to ask for the signal. Each time wakes the Wi-Fi task, so not in every loop().
  bool due(uint32_t now) {
    if (asked_ && now - askedAt_ < askEveryMs) return false;
    asked_ = true;
    askedAt_ = now;
    return true;
  }
  void offline() { weak_ = false; }
  // Whether to look now, with the signal in dBm.
  bool look(uint32_t now, int8_t signal) {
    if (signal > weakDbm) {
      weak_ = false;
      return false;
    }
    if (!weak_) weakSince_ = now;
    weak_ = true;
    if (now - weakSince_ < weakForMs || (looked_ && now - lookedAt_ < everyMs)) return false;
    looked_ = true;
    lookedAt_ = now;
    return true;
  }

 private:
  uint32_t askedAt_ = 0, weakSince_ = 0, lookedAt_ = 0;
  bool asked_ = false, weak_ = false, looked_ = false;
};
}
