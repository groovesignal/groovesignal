#pragma once

#include <cstdint>

// What a press of the microphone's one button does. It mutes at once, holding on for 2 s makes that a hard mute, and a short press while
// muted unmutes when it ends. A press that was already down at the start began before it (a restart, or a finger on the button while
// plugging in): it can mute, but never unmute. The first look can miss it, because a press only counts after 10 ms,
// and the second one can be late.
// Only a press of under 1 s unmutes: who holds on wants a hard mute, and may let go just too soon, or while loop() was busy.
namespace button {
enum Action { nothing, mute, hardMute, unmute };

class Press {
 public:
  // Once per loop(), with what the button did since the last time.
  Action next(uint32_t now, bool down, bool pressed, bool held, bool released, bool listening) {
    if (looks == 0) begun = since = now;
    const bool begins = pressed || (looks == 0 && down), old = looks < 3 || now - begun < 100;
    if (looks < 3) ++looks;
    if (begins) {
      mayUnmute = !old && !listening;
      since = now;
      if (listening) muted = now;
      return listening ? mute : nothing;
    }
    if (held || (released && now - since >= 2000)) {
      mayUnmute = false;
      return hardMute;
    }
    return released && mayUnmute && now - since < 1000 ? unmute : nothing;
  }

  // Whether an unmute from the receiver has to wait: while a finger is on the button, and for a second after it muted.
  bool refuses(uint32_t now, bool down) const { return down || now - muted < 1000; }

 private:
  uint32_t begun = 0, since = 0, muted = 0;
  int looks = 0;
  bool mayUnmute = false;
};
}
