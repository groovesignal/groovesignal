// Runs the microphone's search for the receiver (firmware/lib/finder) on this computer, for tests/test_finder.py.
//   finder addresses <own> <mask>      the addresses it tries, one on a line
//   finder knock <port> <one> <other>  the ones that accept, 0 for the others, and the milliseconds it took
//   finder when <known 0|1> <event>... "12" is a look after 12 minutes when that is due, "12r" the receiver answered then,
//                                      "12o" no Wi-Fi then. Out come the minutes at which it looked, and the pause after it.
//   finder found <in flash> <found>... what is in flash after each, and how often it was written
#include "../firmware/lib/finder/finder.h"

#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <cstring>

uint32_t number(const char* text) { return static_cast<uint32_t>(strtoul(text, nullptr, 0)); }

uint32_t now() {
  using namespace std::chrono;
  return static_cast<uint32_t>(duration_cast<milliseconds>(steady_clock::now().time_since_epoch()).count());
}

struct Storage {  // the part of the Arduino core's Preferences that is used
  uint32_t kept;
  int writes = 0;

  explicit Storage(uint32_t value) : kept(value) {}
  uint32_t getUInt(const char*, uint32_t) { return kept; }
  size_t putUInt(const char* name, uint32_t value) {
    if (strcmp(name, "found")) abort();
    kept = value;
    ++writes;
    return sizeof(value);
  }
};

int main(int argc, char** argv) {
  if (argc < 4) return 1;
  if (!strcmp(argv[1], "addresses")) {
    finder::Addresses addresses(number(argv[2]), number(argv[3]));
    while (const uint32_t next = addresses.next()) printf("%u\n", next);
    if (addresses.next()) return 1;  // the end stays the end
  } else if (!strcmp(argv[1], "knock")) {
    uint32_t two[] = {number(argv[3]), number(argv[4])};
    const uint32_t start = now();
    finder::knock(two, static_cast<uint16_t>(number(argv[2])), now);
    printf("%u %u %u\n", two[0], two[1], now() - start);
  } else if (!strcmp(argv[1], "here")) {
    printf("%d\n", finder::canBeHere(argv[2], number(argv[3]), number(argv[4])));
  } else if (!strcmp(argv[1], "when")) {
    finder::Pause pause;
    for (int i = 3; i < argc; ++i) {
      char* event;
      const uint32_t minute = static_cast<uint32_t>(strtoul(argv[i], &event, 10));
      const uint32_t time = 0xFFFF0000u + minute * 60000;  // the clock starts anew after seven weeks: here within the first minutes
      if (*event == 'r') pause.reached();
      else if (*event == 'o') pause.offline();
      else if (pause.due(time, *argv[2] == '1')) printf("%u %u\n", minute, pause.looked(time));
    }
  } else {
    Storage storage(number(argv[2]));
    finder::Found found;
    found.load(storage);
    for (int i = 3; i < argc; ++i) {
      found.address.store(number(argv[i]));
      found.keep(storage);
      found.keep(storage);
      printf("%u %d\n", storage.kept, storage.writes);
    }
  }
  return 0;
}
