// Updates over Wi-Fi (docs/protocol.md): what the receiver sends, and everything that must be right before the microphone
// starts it. C++11, no allocation, nothing of Arduino, so that tests/test_update.py runs it on a computer.
#pragma once

#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <cstring>

// Raise it with every firmware that goes out: a microphone only takes a higher one.
#define GROOVE_FIRMWARE 7

namespace update {

#define GROOVE_TEXT_OF(value) #value
#define GROOVE_TEXT(value) GROOVE_TEXT_OF(value)
constexpr uint32_t number = GROOVE_FIRMWARE;
constexpr char board[] = "atom-voices3r";
// scripts/sign_firmware.py reads the number and the board from here.
constexpr char label[] = "GrooveSignal firmware " GROOVE_TEXT(GROOVE_FIRMWARE) " for atom-voices3r";
constexpr char opening[] = "GRUPD1\n";  // of the connection it comes over
constexpr size_t hashSize = 32, longestSignature = 72;

inline uint32_t get(const uint8_t* in) {
  return static_cast<uint32_t>(in[0]) << 24 | static_cast<uint32_t>(in[1]) << 16 | static_cast<uint32_t>(in[2]) << 8 | in[3];
}

// What comes before the firmware itself.
struct Offer {
  static constexpr size_t size = 4 + 4 + hashSize + 1 + longestSignature;
  static constexpr size_t longestText = 160;
  uint32_t number, length;
  uint8_t hash[hashSize], signature[longestSignature];
  size_t signatureSize;

  static Offer read(const uint8_t* in) {
    Offer out;
    out.number = get(in);
    out.length = get(in + 4);
    memcpy(out.hash, in + 8, hashSize);
    out.signatureSize = in[8 + hashSize];
    memcpy(out.signature, in + 9 + hashSize, longestSignature);
    return out;
  }

  // What the signature is for. The board is this one, so a firmware for another has the wrong signature here.
  size_t text(char (&out)[longestText]) const {
    int used = snprintf(out, sizeof(out), "GrooveSignal firmware\n%s\n%lu\n%lu\n", board, static_cast<unsigned long>(number),
                        static_cast<unsigned long>(length));
    for (size_t i = 0; i < hashSize; ++i) used += snprintf(out + used, sizeof(out) - used, "%02x", hash[i]);
    return static_cast<size_t>(used);
  }
};

enum Result {
  whole,    // it is in the other slot, and right
  broken,   // it did not arrive, or could not be written: worth another try
  refused,  // the receiver has nothing for this microphone
};

// Puts the receiver's firmware in the slot that is not running. Nothing is written before the signature is right. `link` has
// read(data, size); `slot` has room(), signedWell(text, size, signature, size), begin(), write(data, size) and
// finish(hash), which tells whether what it wrote has that hash and is a firmware, and drop().
template <class Link, class Slot>
Result install(Link& link, Slot& slot, uint8_t* piece, size_t pieceSize, uint32_t& newer) {
  uint8_t head[Offer::size];
  if (!link.read(head, sizeof(head))) return broken;
  const Offer offer = Offer::read(head);
  if (offer.number <= number || !offer.length || offer.length > slot.room() || offer.signatureSize > longestSignature) return refused;
  char text[Offer::longestText];
  const size_t textSize = offer.text(text);
  if (!slot.signedWell(text, textSize, offer.signature, offer.signatureSize)) return refused;
  if (!slot.begin()) return broken;
  for (uint32_t left = offer.length; left;) {
    const size_t next = left < pieceSize ? left : pieceSize;
    if (!link.read(piece, next) || !slot.write(piece, next)) {
      slot.drop();
      return broken;
    }
    left -= next;
  }
  if (!slot.finish(offer.hash)) return broken;
  newer = offer.number;
  return whole;
}

}  // namespace update
