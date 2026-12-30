// Runs the microphone's setup over USB (firmware/lib/usbsetup) on this computer, for tests/test_usbsetup.py.
//   usbsetup <mode> <storage file> <compiled|address|none> [full|keep]    stdin: what comes over USB
// Out comes what it prints, with RESTART where the microphone starts again. The file has a line "name=value" for each stored
// thing. With `full` nothing can be stored. `address` has compiled values with an address and `compiled` a name for the
// receiver; `keep` stores them, as before an update over Wi-Fi.
#include "../firmware/lib/usbsetup/usbsetup.h"

#include <cstdarg>
#include <fstream>
#include <map>
#include <string>

struct Storage {  // the part of the Arduino core's Preferences that is used
  std::map<std::string, std::string> kept;
  bool full;

  size_t getString(const char* name, char* out, size_t capacity) {
    const auto found = kept.find(name);
    if (found == kept.end() || found->second.size() >= capacity) return 0;
    memcpy(out, found->second.c_str(), found->second.size() + 1);
    return found->second.size() + 1;
  }
  size_t putString(const char* name, const char* value) {
    if (full) return 0;
    kept[name] = value;
    return strlen(value);
  }
  bool remove(const char* name) { return kept.erase(name); }
  uint8_t getUChar(const char* name, uint8_t otherwise) {
    return kept.count(name) ? static_cast<uint8_t>(atoi(kept[name].c_str())) : otherwise;
  }
};

struct Usb {  // hands over a few bytes at a time, as the real one can
  std::string in;
  size_t at = 0, piece = 0;

  int available() {
    if (piece == 7) return static_cast<int>(piece = 0);
    return static_cast<int>(in.size() - at);
  }
  int read() {
    ++piece;
    return at < in.size() ? static_cast<uint8_t>(in[at++]) : -1;
  }
  void printf(const char* format, ...) __attribute__((format(printf, 2, 3))) {
    va_list values;
    va_start(values, format);
    vprintf(format, values);
    va_end(values);
  }
};

int main(int argc, char** argv) {
  if (argc < 4) return 1;
  Storage storage;
  storage.full = argc > 4 && !strcmp(argv[4], "full");
  std::ifstream before(argv[2]);
  for (std::string line; std::getline(before, line);) storage.kept[line.substr(0, line.find('='))] = line.substr(line.find('=') + 1);
  Usb usb;
  for (int c; (c = getchar()) != EOF;) usb.in += static_cast<char>(c);
  usbsetup::Values built = {"Built \"in\"", "built-in secret", "receiver.home.example", 9000,
                            "cdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcd"};
  if (!strcmp(argv[3], "address")) strcpy(built.receiver, "192.168.1.9");
  const usbsetup::Values nothing = {"", "", "", 8765, ""};
  while (true) {
    usbsetup::Setup setup(strcmp(argv[3], "none") ? built : nothing);
    setup.load(storage);
    bool again = false;
    while (!again && usb.at < usb.in.size()) again = setup.serve(usb, storage, static_cast<uint8_t>(atoi(argv[1])), true);
    if (!again) {
      // What the Wi-Fi and the connection would get.
      std::ofstream(std::string(argv[2]) + ".used") << setup.values.name << '\n' << setup.values.password << '\n'
          << setup.values.receiver << '\n' << setup.values.port << '\n' << setup.values.key << '\n';
      break;
    }
    puts("RESTART");
  }
  if (argc > 4 && !strcmp(argv[4], "keep")) {
    usbsetup::Setup setup(strcmp(argv[3], "none") ? built : nothing);
    setup.load(storage);
    puts(setup.keep(storage) ? "KEPT" : "NOT KEPT");
  }
  std::ofstream after(argv[2]);
  for (const auto& each : storage.kept) after << each.first << '=' << each.second << '\n';
  return 0;
}
