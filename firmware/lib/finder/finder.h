// Finding the receiver on the microphone's own network (docs/protocol.md): which addresses to try, which of them answer,
// when to look, and storing the one found. C++11, no allocation, nothing of Arduino, so that tests/test_finder.py runs it on
// a computer.
#pragma once

#include <arpa/inet.h>
#include <atomic>
#include <cerrno>
#include <cstddef>
#include <cstdint>
#include <fcntl.h>
#include <netinet/in.h>
#include <sys/select.h>
#include <sys/socket.h>
#include <unistd.h>

namespace finder {

// Addresses are numbers here: 192.168.1.20 is 0xC0A80114.

// Every other address of the subnet, or of the 256 around it when the subnet is larger.
class Addresses {
 public:
  Addresses(uint32_t own, uint32_t mask)
      : own_(own), at_(own & (mask | 0xFFFFFF00)), last_(own | ~(mask | 0xFFFFFF00)) {}

  // 0 after the last one.
  uint32_t next() {
    while (at_ < last_ && ++at_ < last_) {
      if (at_ != own_) return at_;
    }
    return 0;
  }

 private:
  uint32_t own_, at_, last_;
};

// Whether looking makes sense. Whoever gave an address on another network, such as from one for IoT devices, did so because
// the receiver is not on this one.
inline bool canBeHere(const char* given, uint32_t own, uint32_t mask) {
  return !*given || !((ntohl(inet_addr(given)) ^ own) & mask);
}

constexpr int atOnce = 2;
constexpr uint32_t knockMs = 400;
constexpr uint32_t minuteMs = 60000;

// Leaves the addresses that accept a connection, and makes the others 0. Sends nothing to them. `now` gives milliseconds.
template <class Clock>
void knock(uint32_t (&addresses)[atOnce], uint16_t port, Clock now) {
  int sockets[atOnce];
  const uint32_t start = now();
  for (int i = 0; i < atOnce; ++i) {
    sockets[i] = addresses[i] ? socket(AF_INET, SOCK_STREAM, 0) : -1;
    if (sockets[i] < 0) continue;
    sockaddr_in to = sockaddr_in();
    to.sin_family = AF_INET;
    to.sin_port = htons(port);
    to.sin_addr.s_addr = htonl(addresses[i]);
    fcntl(sockets[i], F_SETFL, fcntl(sockets[i], F_GETFL, 0) | O_NONBLOCK);
    if (connect(sockets[i], reinterpret_cast<sockaddr*>(&to), sizeof(to)) && errno != EINPROGRESS) {
      close(sockets[i]);
      sockets[i] = -1;
    }
  }
  for (int i = 0; i < atOnce; ++i) {  // both have the same time: the second one goes on while this waits for the first
    bool accepted = false;
    if (sockets[i] >= 0) {
      const uint32_t took = now() - start;
      timeval left = timeval();
      left.tv_usec = took < knockMs ? (knockMs - took) * 1000 : 0;
      fd_set done;
      FD_ZERO(&done);
      FD_SET(sockets[i], &done);
      int error = 0;
      socklen_t size = sizeof(error);
      accepted = select(sockets[i] + 1, nullptr, &done, nullptr, &left) == 1 &&
                 !getsockopt(sockets[i], SOL_SOCKET, SO_ERROR, &error, &size) && !error;
      close(sockets[i]);
    }
    if (!accepted) addresses[i] = 0;
  }
}

// When to look: at once without an address, else after 5 minutes without the receiver. Then after 5, 15 and every 60 minutes.
class Pause {
 public:
  // The Wi-Fi is up and the receiver did not answer.
  bool due(uint32_t now, bool known) {
    if (!waiting_) {
      waiting_ = true;
      looks_ = 0;
      since_ = now;
      minutes_ = known ? 5 : 0;
    }
    return now - since_ >= minutes_ * minuteMs;
  }
  // Returns the minutes until the next time.
  unsigned looked(uint32_t now) {
    since_ = now;
    minutes_ = looks_ == 0 ? 5 : looks_ == 1 ? 15 : 60;
    if (looks_ < 2) ++looks_;
    return minutes_;
  }
  void reached() { waiting_ = false; }
  // Time without Wi-Fi says nothing about the receiver.
  void offline() {
    if (!looks_) waiting_ = false;
  }

 private:
  bool waiting_ = false;
  int looks_ = 0;
  uint32_t since_ = 0;
  unsigned minutes_ = 0;
};

// Where the receiver was found, 0 for nowhere. It has its own place in flash, and a new set-up over USB removes it.
class Found {
 public:
  std::atomic<uint32_t> address{0};

  template <class Store>
  void load(Store& store) {
    kept_ = store.getUInt("found", 0);
    address.store(kept_);
  }

  // Writes only a new one.
  template <class Store>
  void keep(Store& store) {
    const uint32_t now = address.load();
    if (now == kept_) return;
    kept_ = now;
    store.putUInt("found", now);
  }

 private:
  uint32_t kept_ = 0;
};

}  // namespace finder
