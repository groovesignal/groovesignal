// Runs the microphone's side of the protocol (firmware/lib/protocol) on this computer, for tests/test_protocol.py.
//   protocol [lost ...]    stdin: the number of samples (4 bytes), 16-bit samples, then questions of 6 bytes each
// Hears the sound in frames; those with a number given as `lost` never reach the fingerprints. Out come the levels of
// every frame, then the answers. A question about something never sent gives an "X", where the microphone hangs up.
#include "../firmware/lib/protocol/protocol.h"

#include <cstdio>
#include <cstdlib>
#include <memory>
#include <set>
#include <vector>

int main(int argc, char** argv) {
  std::set<uint32_t> lost;
  for (int i = 1; i < argc; ++i) lost.insert(std::strtoul(argv[i], nullptr, 10));
  uint32_t count = 0;
  if (std::fread(&count, 4, 1, stdin) != 1) return 1;
  std::vector<int16_t> sound(count);
  if (std::fread(sound.data(), 2, count, stdin) != count) return 1;
  std::unique_ptr<protocol::Memory> memory(new protocol::Memory);
  const uint32_t sent = count / protocol::samplesPerFrame;
  for (uint32_t frame = 0; frame < sent; ++frame) {
    const int16_t* samples = &sound[frame * protocol::samplesPerFrame];
    uint8_t packet[protocol::Levels::size];
    protocol::Levels::of(samples).write(frame, packet);
    std::fwrite(packet, 1, sizeof(packet), stdout);
    if (!lost.count(frame)) memory->hear(frame, samples);
  }
  uint8_t asked[protocol::Question::size];
  std::vector<uint8_t> answer(protocol::Question::answerHead + protocol::maxFingerprint);
  while (std::fread(asked, 1, sizeof(asked), stdin) == sizeof(asked)) {
    const protocol::Question question = protocol::Question::read(asked);
    if (!question.sensible(sent)) {
      std::fputc('X', stdout);
      continue;
    }
    const size_t size = memory->fingerprint(question.last, question.frames, &answer[protocol::Question::answerHead],
                                            protocol::maxFingerprint);
    question.writeHead(size, answer.data());
    std::fwrite(answer.data(), 1, protocol::Question::answerHead + size, stdout);
  }
  return 0;
}
