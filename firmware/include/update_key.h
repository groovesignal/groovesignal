// The public half of the key that updates over Wi-Fi are signed with. "python3 -m scripts.sign_firmware --new-key" writes it.
// Without one the microphone takes no updates over Wi-Fi, only over USB.
#pragma once
#define GROOVE_UPDATE_KEY \
  "-----BEGIN PUBLIC KEY-----\n" \
  "MFkwEwYHKoZIzj0CAQYIKoZIzj0DAQcDQgAEUPss3rSPgVEp4OAdn1Aid241Qkz9\n" \
  "zG6AzMuCi8nW3dQeFRWR6F5FlZQ+27SAxrZTV6atlD8pUXF3UYGZtQWvlw==\n" \
  "-----END PUBLIC KEY-----\n"
