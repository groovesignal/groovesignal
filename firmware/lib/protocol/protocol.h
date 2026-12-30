// What the microphone tells the receiver (docs/protocol.md, backend/protocol.py): how loud each frame was, and the
// fingerprint of a stretch when asked. There is no message with sound in it. C++11, no allocation, nothing of Arduino,
// so that tests/test_protocol.py runs it on a computer.
#pragma once

#include <fingerprint.h>

namespace protocol {

constexpr int samplesPerFrame = 640;  // 40 ms
constexpr int spectraPerFrame = samplesPerFrame / fingerprint::hop;
constexpr int framesPerSecond = fingerprint::sampleRate / samplesPerFrame;
constexpr int longestStretch = 12 * framesPerSecond;
constexpr size_t maxFingerprint = 16384;  // 12 seconds of music are 1 to 7 KB
constexpr char listening[] = "GRMIC2\n";  // opens the connection, with the version in it
constexpr char welcome[] = "ok\n";        // the receiver's answer; before it the microphone does not listen
constexpr char control[] = "GRCTL1\n";    // opens the other connection

inline uint8_t* put(uint8_t* out, uint32_t value, int bytes) {
  while (bytes--) *out++ = static_cast<uint8_t>(value >> (8 * bytes));
  return out;
}

inline uint32_t get(const uint8_t* in, int bytes) {
  uint32_t value = 0;
  while (bytes--) value = value << 8 | *in++;
  return value;
}

struct Levels {
  static constexpr size_t size = 17;
  uint32_t loudness, sharpness;  // in parts of 65536
  uint16_t peak, clipped;

  // Sharpness is the loudness of only the high sounds: what is left when each sample is taken from the next, which
  // rumble hardly survives. The receiver listens for a run-off groove with it.
  static Levels of(const int16_t* samples) {
    uint64_t squares = 0, steps = 0;
    Levels found = {0, 0, 0, 0};
    for (int i = 0; i < samplesPerFrame; ++i) {
      const int32_t here = samples[i], loud = here < 0 ? -here : here;
      squares += static_cast<uint32_t>(loud) * static_cast<uint32_t>(loud);
      if (loud > found.peak) found.peak = static_cast<uint16_t>(loud);
      found.clipped = static_cast<uint16_t>(found.clipped + (here == INT16_MIN || here == INT16_MAX));
      if (!i) continue;
      const int64_t step = here - samples[i - 1];
      steps += static_cast<uint64_t>(step * step);
    }
    found.loudness = root(squares, samplesPerFrame);
    found.sharpness = root(steps, samplesPerFrame - 1);
    return found;
  }

  void write(uint32_t frame, uint8_t* out) const {
    *out++ = 'L';
    out = put(out, frame, 4);
    out = put(out, loudness, 4);
    out = put(out, sharpness, 4);
    out = put(out, peak, 2);
    put(out, clipped, 2);
  }

 private:
  static uint32_t root(uint64_t sum, int count) {
    return static_cast<uint32_t>(sqrt(static_cast<double>(sum) / count) * 65536 + 0.5);
  }
};

// The receiver asks for the fingerprint of the frames up to `last`.
struct Question {
  static constexpr size_t size = 6;
  uint32_t last;
  uint16_t frames;

  static Question read(const uint8_t* in) { return {get(in, 4), static_cast<uint16_t>(get(in + 4, 2))}; }

  // Whether it is about frames that were sent: numbers 0 to sent - 1.
  bool sensible(uint32_t sent) const {
    return last < sent && frames >= 1 && frames <= longestStretch && frames - 1u <= last;
  }

  // The head of the answer. The fingerprint follows, of `bytes` bytes; 0 when there is none.
  static constexpr size_t answerHead = 9;
  void writeHead(size_t bytes, uint8_t* out) const {
    *out++ = 'F';
    out = put(out, last, 4);
    out = put(out, frames, 2);
    put(out, static_cast<uint32_t>(bytes), 2);
  }
};

// What the microphone remembers of the sound: only peaks, when, which tone and how loud.
class Memory {
 public:
  // A number that does not follow the last one means lost sound: it begins anew, as a fingerprint across it is wrong.
  void hear(uint32_t frame, const int16_t* samples) {
    if (frame != newest_ + 1) print_.clear();
    newest_ = frame;
    print_.push(samples, samplesPerFrame);
  }

  void clear() { print_.clear(); }

  bool reached(uint32_t frame) const { return static_cast<int32_t>(newest_ - frame) >= 0; }

  // Returns the size, or 0 when it does not remember all of the stretch.
  size_t fingerprint(uint32_t last, uint16_t frames, uint8_t* out, size_t capacity) const {
    const uint64_t back = (static_cast<uint64_t>(newest_ - last) + frames) * spectraPerFrame;
    if (!reached(last) || back > print_.spectra()) return 0;
    return print_.encode(print_.spectra() - static_cast<uint32_t>(back), frames * spectraPerFrame, out, capacity);
  }

 private:
  fingerprint::Fingerprinter<float> print_;
  uint32_t newest_ = UINT32_MAX;
};

}  // namespace protocol
