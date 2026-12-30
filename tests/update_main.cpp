// Runs the microphone's side of an update (firmware/lib/update) on this computer, for tests/test_update.py.
//   update <room> <right signature in hex> <file for the slot> <the write that fails, or -1> < what the receiver sends
// Prints the result, the text that was signed (when it got that far), and what happened to the slot. The hash is a simple one:
// the real one, and the check of the signature, are mbedTLS's.
#include "../firmware/lib/update/update.h"

#include <cstdlib>
#include <string>

struct Link {
  bool read(uint8_t* out, size_t size) { return fread(out, 1, size, stdin) == size; }
};

struct Slot {
  size_t space;
  std::string expected, file, text, happened;
  long failing;
  uint8_t sums[update::hashSize] = {};
  uint32_t at = 0;
  FILE* out = nullptr;

  size_t room() const { return space; }
  bool signedWell(const char* signed_, size_t size, const uint8_t* signature, size_t signatureSize) {
    text.assign(signed_, size);
    return expected == std::string(reinterpret_cast<const char*>(signature), signatureSize);
  }
  bool begin() {
    happened += "begin ";
    out = fopen(file.c_str(), "wb");
    return out;
  }
  bool write(const uint8_t* data, size_t size) {
    if (failing >= 0 && !failing--) return false;
    for (size_t i = 0; i < size; ++i, ++at) sums[at % sizeof(sums)] = static_cast<uint8_t>(sums[at % sizeof(sums)] * 31 + data[i]);
    return fwrite(data, 1, size, out) == size;
  }
  bool finish(const uint8_t* hash) {
    fclose(out);
    happened += "finish ";
    return !memcmp(hash, sums, sizeof(sums));
  }
  void drop() {
    fclose(out);
    happened += "drop ";
  }
};

int main(int argc, char** argv) {
  if (argc != 5) return 1;
  Link link;
  Slot slot;
  slot.space = strtoul(argv[1], nullptr, 10);
  slot.expected = argv[2];
  slot.file = argv[3];
  slot.failing = atol(argv[4]);
  uint8_t piece[4096];
  uint32_t newer = 0;
  const update::Result result = update::install(link, slot, piece, sizeof(piece), newer);
  printf("%s %lu\n%s\n%s\n", result == update::whole ? "whole" : result == update::broken ? "broken" : "refused",
         static_cast<unsigned long>(newer), slot.happened.c_str(), slot.text.c_str());
  return 0;
}
