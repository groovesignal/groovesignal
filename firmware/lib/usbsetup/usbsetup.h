// Set-up over USB (docs/protocol.md): the Wi-Fi, the receiver's address and the key arrive as one line, which is stored as
// it came, whole or not at all. C++11, no allocation, nothing of Arduino, so that tests/test_usbsetup.py runs it on a computer.
#pragma once

#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>

namespace usbsetup {

struct Values {
  char name[33];      // of the Wi-Fi
  char password[65];  // of the Wi-Fi; empty for an open one
  char receiver[64];  // empty to look for it; one that was compiled in may be longer than an address
  uint16_t port;
  char key[65];

  bool whole() const { return *name && strlen(key) == 64; }
};

constexpr char command[] = "setup ";
constexpr size_t commandSize = sizeof(command) - 1;
// Name and password in hex, address, port, key and four spaces.
constexpr size_t longestFields = 64 + 128 + 15 + 5 + 64 + 4;
constexpr size_t longestLine = commandSize + longestFields;

inline int hexDigit(char c) {
  return c >= '0' && c <= '9' ? c - '0' : c >= 'a' && c <= 'f' ? c - 'a' + 10 : c >= 'A' && c <= 'F' ? c - 'A' + 10 : -1;
}

inline bool allHex(const char* text) {
  while (*text && hexDigit(*text) >= 0) ++text;
  return !*text;
}

// These two write to memory that is all zeros, so the end of the text is there already.
inline bool copy(const char* in, size_t size, char* out, size_t capacity) {
  if (size >= capacity) return false;
  memcpy(out, in, size);
  return true;
}

// Hex, so that a name or a password can hold anything except control characters.
inline bool unhex(const char* in, size_t size, char* out, size_t capacity) {
  if (size % 2 || size / 2 >= capacity) return false;
  for (; size; size -= 2, in += 2) {
    const int high = hexDigit(in[0]), low = hexDigit(in[1]), byte = high * 16 + low;
    if (high < 0 || low < 0 || byte < 32 || byte == 127) return false;
    *out++ = static_cast<char>(byte);
  }
  return true;
}

inline bool isAddress(const char* text) {
  unsigned a, b, c, d;
  char again[48];
  if (sscanf(text, "%3u.%3u.%3u.%3u", &a, &b, &c, &d) != 4 || a > 255 || b > 255 || c > 255 || d > 255) return false;
  snprintf(again, sizeof(again), "%u.%u.%u.%u", a, b, c, d);
  return !strcmp(text, again) && a != 0 && a != 127 && a < 224 && !(a == 169 && b == 254);
}

// "<name in hex> <password in hex> <address or nothing> <port> <key>". Returns what is wrong, or null; `out` changes only
// when everything is right.
inline const char* parse(const char* fields, Values& out) {
  const char* field[5];
  size_t size[5];
  for (int i = 0; i < 5; ++i) {
    field[i] = fields;
    size[i] = strcspn(fields, " ");
    fields += size[i];
    if ((*fields == 0) != (i == 4)) return "this is not a whole set-up line";
    if (*fields) ++fields;
  }
  Values read = Values();
  if (!size[0] || !unhex(field[0], size[0], read.name, sizeof(read.name))) return "the Wi-Fi name must have 1 to 32 bytes";
  const size_t password = size[1] / 2;
  if (!unhex(field[1], size[1], read.password, sizeof(read.password)) || (password && password < 8) ||
      (password == 64 && !allHex(read.password))) {
    return "the Wi-Fi password must have 8 to 63 characters";
  }
  if (!copy(field[2], size[2], read.receiver, sizeof(read.receiver)) || (size[2] && !isAddress(read.receiver))) {
    return "the receiver's address must look like 192.168.1.20";
  }
  char port[6] = "", again[24];
  const bool fits = copy(field[3], size[3], port, sizeof(port));
  const long number = atol(port);
  snprintf(again, sizeof(again), "%ld", number);
  if (!fits || strcmp(port, again) || number < 1 || number > 65535) return "the port must be 1 to 65535";
  read.port = static_cast<uint16_t>(number);
  if (size[4] != 64 || !copy(field[4], size[4], read.key, sizeof(read.key)) || !allHex(read.key)) {
    return "the key must have 64 characters, only 0-9 and a-f";
  }
  out = read;
  return nullptr;
}

class Setup {
 public:
  Values values;

  explicit Setup(const Values& compiled) : values(compiled), source_(compiled.whole() ? "compiled" : "none") {}

  // Stored values win over compiled ones.
  template <class Store>
  void load(Store& store) {
    char fields[longestFields + 1] = "";
    if (store.getString("setup", fields, sizeof(fields)) && !parse(fields, values)) source_ = "stored";
  }

  // Stores values that were compiled in: a firmware that comes over Wi-Fi does not have them. False when it cannot.
  template <class Store>
  bool keep(Store& store) const {
    if (strcmp(source_, "compiled")) return true;
    char fields[longestFields + 1];
    size_t used = hexed(values.name, fields, 0);
    used = hexed(values.password, fields, used);
    snprintf(fields + used, sizeof(fields) - used, "%s %u %s", values.receiver, static_cast<unsigned>(values.port), values.key);
    Values checked;
    const bool kept = !parse(fields, checked) && store.putString("setup", fields);
    memset(fields, 0, sizeof(fields));
    return kept;
  }

  // Reads what came over USB and answers. True when new values are stored; they count from the next start. A mute that
  // could not be saved would be lost there, so then it refuses.
  template <class Port, class Store>
  bool serve(Port& usb, Store& store, uint8_t mode, bool online) {
    while (usb.available() > 0) {
      const int c = usb.read();
      if (c < 0) break;
      if (c != '\n') {
        // One place more than the longest right line, so a line that is cut off here is always a wrong one.
        if (c != '\r' && used_ < sizeof(line_) - 1) line_[used_++] = static_cast<char>(c);
        continue;
      }
      line_[used_] = 0;
      used_ = 0;
      if (!*line_) continue;
      if (!strcmp(line_, "setup?")) {
        tell(usb, online);
        continue;
      }
      const char* wrong = save(store, mode);
      memset(line_, 0, sizeof(line_));
      // Each answer in one piece and on a line of its own: other tasks print too.
      if (!wrong) {
        usb.printf("\nsetup ok\n");
        return true;
      }
      usb.printf("\nsetup error: %s\n", wrong);
    }
    return false;
  }

 private:
  template <class Port>
  void tell(Port& usb, bool online) const {
    if (!values.whole()) usb.printf("\nsetup none\n");
    else usb.printf("\nsetup %s wifi=%s receiver=%s port=%u name=%s\n", source_, online ? "on" : "off",
                    *values.receiver ? values.receiver : "automatic", static_cast<unsigned>(values.port), values.name);
  }

  static size_t hexed(const char* text, char* out, size_t used) {
    for (; *text; ++text) used += static_cast<size_t>(snprintf(out + used, 3, "%02x", static_cast<uint8_t>(*text)));
    out[used++] = ' ';
    return used;
  }

  template <class Store>
  const char* save(Store& store, uint8_t mode) const {
    Values checked;
    if (strncmp(line_, command, commandSize)) return "this is not a whole set-up line";
    if (const char* wrong = parse(line_ + commandSize, checked)) return wrong;
    if (store.getUChar("mode", 0) != mode || !store.putString("setup", line_ + commandSize)) return "the microphone could not store it";
    store.remove("found");  // where it found the receiver before (finder.h)
    return nullptr;
  }

  const char* source_;
  char line_[longestLine + 2];
  size_t used_ = 0;
};

}  // namespace usbsetup
