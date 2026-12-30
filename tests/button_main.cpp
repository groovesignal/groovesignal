// The button of the microphone: reads "mode steps", where each step is one loop() and 50 ms, or 200 with a ".", and says the mode after them. See test_button.py.
#include "../firmware/lib/button/button.h"
#include <cstring>
#include <iostream>
#include <string>
// u: not pressed, m: down but not noticed yet, d: down, H: down and held for 2 s in this step. "!" is a restart. r and R: like u and d, and the receiver asks to unmute. Modes: 0 muted, 1 unmuted, 2 hard muted
int main() {
  int mode;
  std::string steps;
  while (std::cin >> mode >> steps) {
    button::Press press;
    unsigned now = 4000000000u;
    bool was = !std::strchr("umr", steps[0]);  // M5.begin() looked already, so a finger that is on the button is no news in loop()
    for (std::size_t i = 0; i < steps.size(); ++i) {
      if (steps[i] == '.') {
        now += 150;
        continue;
      }
      if (steps[i] == '!') {
        press = button::Press();
        was = i + 1 < steps.size() && !std::strchr("umr", steps[i + 1]);
        continue;
      }
      const bool down = !std::strchr("umr", steps[i]);
      const button::Action action = press.next(now += 50, down, down && !was, steps[i] == 'H', was && !down, mode == 1);
      if (action != button::nothing) mode = action == button::mute ? 0 : action == button::hardMute ? 2 : 1;
      if ((steps[i] == 'r' || steps[i] == 'R') && mode == 0 && !press.refuses(now, down)) mode = 1;
      was = down;
    }
    std::cout << mode << "\n";
  }
}
