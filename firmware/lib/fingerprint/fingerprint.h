// The Shazam-compatible fingerprint of a stream of sound, made on the microphone, so that no sound has to leave it.
//
// A C++ version of scripts/songrec (algorithm.py and signature_format.py), which comes from SongRec by
// Marin Moulinier (https://github.com/marin-m/SongRec). Like SongRec it is licensed GPL-3.0-or-later; the text is
// in scripts/songrec/LICENSE.
//
// It listens without a break and remembers only peaks: when, which tone, how loud. A signature is written for any
// stretch it still remembers. With Real = double, and without merged multiply-adds (-ffp-contract=off), it gives the
// bytes the Python code gives (tests/test_fingerprint.py); the microphone uses float, which its processor calculates
// with directly. C++11, no allocation, nothing of Arduino.
//
// Not safe to use from two tasks at once: call push(), clear() and encode() from one task or under one lock, or a
// mute could leave sound behind. After clear() the numbers of the spectra begin at 0 again.
#pragma once

#include <math.h>
#include <stddef.h>
#include <stdint.h>
#include <string.h>

namespace fingerprint {

constexpr int sampleRate = 16000;
constexpr int hop = 128;        // samples between two spectra: 125 spectra a second
constexpr int window = 2048;    // samples in one spectrum
constexpr int half = window / 2;
// Only peaks from 250 to 5500 Hz are kept. A peak is moved by less than half a bin, so no other bin can give one.
constexpr int firstPeak = 32;
constexpr int lastPeak = 704;
constexpr int firstBin = firstPeak - 10;  // a peak is compared with bins 10 below to 8 above it,
constexpr int spreadBins = lastPeak + 8 - firstBin + 1;
constexpr int powerBins = spreadBins + 2;  // and each of those stands for itself and the two above
constexpr int powerRows = 46;    // a peak is judged when 45 later spectra are known,
constexpr int spreadRows = 91;   // against spectra up to 45 before it
constexpr int peakCapacity = 4096;
constexpr int bands = 4;

template <typename Real>
class Fingerprinter {
 public:
  Fingerprinter() {
    const double turn = 2 * acos(-1.0) / window;
    for (int i = 0; i < half; ++i) {
      cosine_[i] = static_cast<Real>(cos(turn * i));
      sine_[i] = static_cast<Real>(sin(turn * i));
      // A Hann window of 2,050 points without its two zeros; the second half mirrors the first.
      hann_[i] = static_cast<Real>(0.5 - 0.5 * cos(2 * acos(-1.0) * (i + 1) / (window + 1)));
      int reversed = 0;
      for (int bit = 1; bit < half; bit <<= 1) reversed = reversed << 1 | ((i & bit) != 0);
      reversed_[i] = static_cast<uint16_t>(reversed);
    }
    clear();
  }

  // Forgets everything heard, as muting must.
  void clear() {
    memset(samples_, 0, sizeof(samples_));
    memset(work_, 0, sizeof(work_));
    memset(power_, 0, sizeof(power_));
    memset(spread_, 0, sizeof(spread_));
    memset(peaks_, 0, sizeof(peaks_));
    position_ = filled_ = 0;
    spectra_ = found_ = 0;
  }

  void push(const int16_t* heard, size_t count) {
    // Before a counter runs over, after 300 days or more, begin again.
    if (spectra_ > 0xFFFF0000u || found_ > 0xFFFF0000u) clear();
    while (count) {
      const size_t room = static_cast<size_t>(hop - filled_);
      const size_t taken = count < room ? count : room;
      memcpy(samples_ + position_ + filled_, heard, taken * sizeof(*heard));
      heard += taken;
      count -= taken;
      filled_ += static_cast<int>(taken);
      if (filled_ < hop) return;
      filled_ = 0;
      position_ = (position_ + hop) % window;
      measure(power_[spectra_ % powerRows]);
      judge();
    }
  }

  // For tests: a spectrum calculated elsewhere, from firstBin on.
  void pushSpectrum(const Real* powers) {
    memcpy(power_[spectra_ % powerRows], powers, sizeof(power_[0]));
    judge();
  }

  // Spectra so far. Number n (from 0) ends with sample (n + 1) * hop.
  uint32_t spectra() const { return spectra_; }
  uint32_t peaksFound() const { return found_; }

  // Writes the signature of `count` spectra from number `first` on, as Shazam reads it. Returns its size, or 0
  // when the stretch is not known (any more) or does not fit into `capacity`.
  size_t encode(uint32_t first, uint32_t count, uint8_t* out, size_t capacity) const {
    constexpr size_t header = 48, start = header + 8;
    if (!count || first > spectra_ || count > spectra_ - first || capacity < start) return 0;
    const uint32_t oldest = found_ > peakCapacity ? found_ - peakCapacity : 0;
    // The peak forgotten last was found no later than the oldest one left.
    if (oldest && peaks_[oldest % peakCapacity].spectrum >= first) return 0;
    size_t size = start;
    for (int band = 0; band < bands; ++band) {
      const size_t head = size;
      size += 8;
      uint32_t previous = 0;
      for (uint32_t i = oldest; i != found_; ++i) {
        const Peak& peak = peaks_[i % peakCapacity];
        if (peak.band != band || peak.spectrum < first || peak.spectrum - first >= count) continue;
        const uint32_t at = peak.spectrum - first;
        const bool far = at - previous >= 255;
        if (size + (far ? 10 : 5) > capacity) return 0;
        if (far) {
          out[size++] = 0xFF;
          size = put(out, size, at, 4);
          previous = at;
        }
        out[size++] = static_cast<uint8_t>(at - previous);
        size = put(out, size, peak.magnitude, 2);
        size = put(out, size, peak.bin, 2);
        previous = at;
      }
      if (size == head + 8) {  // a band without peaks is left out
        size = head;
        continue;
      }
      put(out, head, 0x60030040u + band, 4);
      put(out, head + 4, static_cast<uint32_t>(size - head - 8), 4);
      while (size % 4) {
        if (size == capacity) return 0;
        out[size++] = 0;
      }
    }
    memset(out, 0, start);
    const uint32_t rest = static_cast<uint32_t>(size - header);
    put(out, 0, 0xCAFE2580u, 4);
    put(out, 8, rest, 4);
    put(out, 12, 0x94119C00u, 4);
    put(out, 28, 3u << 27, 4);  // 16 kHz
    put(out, 40, count * hop + sampleRate * 24 / 100, 4);
    put(out, 44, (15u << 19) + 0x40000u, 4);
    put(out, 48, 0x40000000u, 4);
    put(out, 52, rest, 4);
    put(out, 4, crc32(out + 8, size - 8), 4);
    return size;
  }

 private:
  struct Peak {
    uint32_t spectrum;
    uint16_t magnitude;
    uint16_t bin;  // in 64ths
    uint8_t band;
  };

  static Real larger(Real a, Real b) { return a > b ? a : b; }

  static size_t put(uint8_t* out, size_t at, uint32_t value, int bytes) {
    for (int i = 0; i < bytes; ++i) out[at++] = static_cast<uint8_t>(value >> (8 * i));
    return at;
  }

  static uint32_t crc32(const uint8_t* data, size_t size) {
    uint32_t crc = 0xFFFFFFFFu;
    while (size--) {
      crc ^= *data++;
      for (int bit = 0; bit < 8; ++bit) crc = crc >> 1 ^ (crc & 1 ? 0xEDB88320u : 0);
    }
    return ~crc;
  }

  // The power of each bin of the last 2,048 samples.
  void measure(Real* powers) {
    // Two real samples make one complex number, so that an FFT of half the size is enough.
    for (int i = 0; i < half; ++i) {
      const int a = 2 * i, b = a + 1;
      Real* z = work_ + 2 * reversed_[i];
      z[0] = samples_[(position_ + a) % window] * hann_[a < half ? a : window - 1 - a];
      z[1] = samples_[(position_ + b) % window] * hann_[b < half ? b : window - 1 - b];
    }
    for (int size = 1; size < half; size *= 2) {
      const int step = half / size;
      for (int k = 0; k < size; ++k) {
        const Real c = cosine_[k * step], s = sine_[k * step];
        for (int i = k; i < half; i += 2 * size) {
          Real* a = work_ + 2 * i;
          Real* b = a + 2 * size;
          const Real re = b[0] * c + b[1] * s, im = b[1] * c - b[0] * s;
          b[0] = a[0] - re;
          b[1] = a[1] - im;
          a[0] += re;
          a[1] += im;
        }
      }
    }
    for (int i = 0; i < powerBins; ++i) {
      const int k = firstBin + i;
      const Real* z = work_ + 2 * k;
      const Real* y = work_ + 2 * (half - k);
      const Real evenRe = z[0] + y[0], evenIm = z[1] - y[1];
      const Real oddRe = z[1] + y[1], oddIm = y[0] - z[0];
      const Real re = evenRe + oddRe * cosine_[k] + oddIm * sine_[k];
      const Real im = evenIm + oddIm * cosine_[k] - oddRe * sine_[k];
      powers[i] = larger((re * re + im * im) / (4 * 131072), static_cast<Real>(1e-10));
    }
  }

  Real* spreadRow(uint32_t back) { return spread_[(spectra_ + spreadRows - back) % spreadRows]; }

  // Takes in the newest spectrum, then looks for peaks in the one 45 before it.
  void judge() {
    const Real* newest = power_[spectra_ % powerRows];
    Real* spread = spreadRow(0);
    Real* former[3] = {spreadRow(1), spreadRow(3), spreadRow(6)};
    for (int i = 0; i < spreadBins; ++i) {
      Real highest = larger(larger(newest[i], newest[i + 1]), newest[i + 2]);
      spread[i] = highest;
      for (Real* row : former) row[i] = highest = larger(row[i], highest);
    }
    ++spectra_;
    if (spectra_ < powerRows) return;
    // "Back" counts from the next spectrum, so 1 is the newest.
    const Real* power = power_[(spectra_ - powerRows) % powerRows];
    const Real* beside = spreadRow(49);
    static const int8_t around[] = {-10, -7, -4, -3, 1, 2, 5, 8};
    static const uint8_t others[] = {53, 45, 91, 84, 77, 70, 63, 56, 42, 35, 28, 21, 14, 7};
    for (int i = firstPeak - firstBin; i <= lastPeak - firstBin; ++i) {
      const Real here = power[i];
      if (here < static_cast<Real>(1.0 / 64) || here < beside[i - 1]) continue;
      bool highest = true;
      for (int8_t offset : around) highest = highest && here > beside[i + offset];
      for (uint8_t back : others) highest = highest && here > spreadRow(back)[i - 1];
      if (highest) keep(i + firstBin, magnitude(here), magnitude(power[i - 1]), magnitude(power[i + 1]));
    }
  }

  // Peaks are few, so they are worked out in double precision on the microphone too.
  static double magnitude(Real power) {
    const double exact = static_cast<double>(power);
    return log(exact > 1.0 / 64 ? exact : 1.0 / 64) * 1477.3 + 6144;
  }

  void keep(int bin, double here, double before, double after) {
    const double sharpness = here * 2 - before - after;
    const double exact = bin * 64 + (sharpness > 0 ? (after - before) * 32 / sharpness : 0);
    const double hertz = exact * (sampleRate / 2.0 / half / 64);
    if (hertz < 250 || hertz > 5500) return;
    Peak& peak = peaks_[found_++ % peakCapacity];
    peak.spectrum = spectra_ - powerRows;
    peak.magnitude = static_cast<uint16_t>(here);
    peak.bin = static_cast<uint16_t>(exact);
    peak.band = hertz < 520 ? 0 : hertz < 1450 ? 1 : hertz < 3500 ? 2 : 3;
  }

  Real cosine_[half], sine_[half], hann_[half];
  uint16_t reversed_[half];
  int16_t samples_[window];
  Real work_[window];
  Real power_[powerRows][powerBins];
  Real spread_[spreadRows][spreadBins];
  Peak peaks_[peakCapacity];
  int position_, filled_;
  uint32_t spectra_, found_;
};

}  // namespace fingerprint
