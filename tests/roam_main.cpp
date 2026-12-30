// When the microphone looks for a stronger access point: reads "start signal milliseconds ...", goes through the time in steps of 1 ms like loop()
// and says when it looked, in ms since the start, then how often it asked for the signal. 0 is a time without Wi-Fi. See test_roam.py.
#include "../firmware/lib/roam/roam.h"
#include <iostream>
#include <sstream>
#include <string>
int main() {
  std::string line;
  while (std::getline(std::cin, line)) {
    std::istringstream in(line);
    uint32_t start, lasts, at = 0, asked = 0;
    int signal;
    in >> start;
    roam::Watch watch;
    while (in >> signal >> lasts) {
      for (const uint32_t end = at + lasts; at != end; ++at) {
        if (!watch.due(start + at)) continue;
        if (!signal) {
          watch.offline();
          continue;
        }
        ++asked;
        if (watch.look(start + at, signal)) std::cout << at << " ";
      }
    }
    std::cout << asked << "\n";
  }
}
