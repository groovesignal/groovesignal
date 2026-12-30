// Runs the microphone's fingerprint on this computer, for tests/test_fingerprint.py.
//   fingerprint float|double [from count]    16-bit samples in, the signature out
//   fingerprint spectra                      the same from finished spectra (doubles), to test everything but the FFT
#include "../firmware/lib/fingerprint/fingerprint.h"

#include <algorithm>
#include <cstdio>
#include <cstdlib>
#include <memory>
#include <string>
#include <vector>

template <typename Real>
int run(const std::vector<char>& in, bool spectra, int argc, char** argv) {
  std::unique_ptr<fingerprint::Fingerprinter<Real>> made(new fingerprint::Fingerprinter<Real>);
  if (spectra) {
    const size_t row = fingerprint::powerBins * sizeof(Real);
    for (size_t at = 0; at + row <= in.size(); at += row) made->pushSpectrum(reinterpret_cast<const Real*>(&in[at]));
  } else {
    // In pieces of changing size, as nothing promises that they are a whole number of spectra.
    const size_t count = in.size() / 2;
    const int16_t* heard = reinterpret_cast<const int16_t*>(in.data());
    for (size_t at = 0, piece = 1; at < count; at += piece, piece = piece % 700 + 37) {
      piece = std::min(piece, count - at);
      made->push(heard + at, piece);
    }
  }
  const uint32_t first = argc > 3 ? std::strtoul(argv[2], nullptr, 10) : 0;
  const uint32_t count = argc > 3 ? std::strtoul(argv[3], nullptr, 10) : made->spectra();
  std::vector<uint8_t> out(1 << 16);
  const size_t size = made->encode(first, count, out.data(), out.size());
  std::fwrite(out.data(), 1, size, stdout);
  std::fprintf(stderr, "%u spectra, %u peaks, %zu bytes, %zu bytes of memory\n", made->spectra(), made->peaksFound(),
               size, sizeof(*made));
  return size ? 0 : 2;
}

int main(int argc, char** argv) {
  const std::string mode = argc > 1 ? argv[1] : "";
  std::vector<char> in;
  char buffer[65536];
  for (size_t got; (got = std::fread(buffer, 1, sizeof(buffer), stdin)) > 0;) in.insert(in.end(), buffer, buffer + got);
  if (mode == "float") return run<float>(in, false, argc, argv);
  if (mode == "double" || mode == "spectra") return run<double>(in, mode == "spectra", argc, argv);
  std::fprintf(stderr, "usage: fingerprint float|double [from count] | spectra\n");
  return 1;
}
