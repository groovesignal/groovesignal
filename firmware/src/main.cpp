#include <Arduino.h>
#include <M5Unified.h>
#include <Preferences.h>
#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <atomic>
#include <esp_heap_caps.h>
#include <esp_log.h>
#include <esp_ota_ops.h>
#include <esp_system.h>
#include <esp_task_wdt.h>
#include <esp_wifi.h>
#include <button.h>
#include <finder.h>
#include <mbedtls/pk.h>
#include <mbedtls/sha256.h>
#include <memory>
#include <new>
#include <protocol.h>
#include <roam.h>
#include <update.h>
#include <update_key.h>
#include <usbsetup.h>
#if __has_include("local_config.h")
#include "local_config.h"
#else
#include "config_example.h"
#endif

// The sound stays in this file: loop() takes it from the codec, measures how loud it is and hands it to
// fingerprintTask(), which keeps only peaks of it. networkTask(), the one that sends, is given levels and fingerprints.
namespace {
using protocol::samplesPerFrame;
constexpr int captureLed = 2; // External active-high LED on the expansion port.
constexpr uint8_t ampEnable = 18;
// ES8311 analog mic PGA, 3 dB per step (0-10). M5Unified leaves it at 0 dB, which put a full record side
// at peaks near -27 dBFS and only ~15 dB above the room floor; +12 dB keeps ample headroom.
constexpr uint8_t codecAddress = 0x18;
constexpr uint8_t micPgaRegister = 0x14;
constexpr uint8_t micPgaSteps = 4;
constexpr uint8_t micInputMic1 = 0x10;
struct Frame {
  uint32_t epoch;
  uint32_t sequence;
  int16_t samples[samplesPerFrame];
};
struct FrameLevels {
  uint32_t epoch;
  uint32_t sequence;
  protocol::Levels levels;
};
// Sound for the fingerprints. The slowest frame took 17 of its 40 ms, so 480 ms is plenty. In memory of our own, to
// wipe it on mute.
constexpr int queuedSounds = 12;
uint8_t soundsMemory[queuedSounds * sizeof(Frame)];
StaticQueue_t soundsQueue;
QueueHandle_t sounds;
// A second of levels rides out Wi-Fi stalls; the receiver takes a longer loss as a new start anyway.
QueueHandle_t levels;
struct Remembered {  // in PSRAM, 470 KB
  protocol::Memory memory;  // under the lock
  uint8_t answer[protocol::Question::answerHead + protocol::maxFingerprint];  // networkTask() only
};
Remembered* remembered;
SemaphoreHandle_t lock;
// Odd generations enable streaming. Every mute transition invalidates old frames.
std::atomic<uint32_t> generation{0};
std::atomic<uint32_t> connectedGeneration{0};

// Hard mute is set and cleared only by the physical button; the receiver can neither lift nor bypass it.
enum Mode : uint8_t { modeMuted = 0, modeUnmuted = 1, modeHardMuted = 2 };
constexpr uint32_t hardMuteHoldMs = 2000;
// The Arduino core stops auto-reconnecting after some failures (an access point refusing the Atom gives
// reason 202, AUTH_FAIL), which would strand it offline. Kick a reconnect while offline, and reboot as a
// last resort; the saved mode, including a hard mute, is restored at boot.
constexpr uint32_t wifiRetryMs = 20000;
constexpr uint32_t wifiRebootMs = 10 * 60 * 1000;
// The ESP32 never roams on its own: moved to another room, it stays on the far access point even
// when a much stronger one is near, and loses sound. While the signal stays
// weak, look for the same network on a stronger access point and move if it is clearly better. A move costs
// about a second, which the receiver counts as silence.
constexpr int8_t roamBetterDb = 8;  // move only to an access point at least this much stronger
std::atomic<uint8_t> mode{modeMuted};
// The control task only requests; loop() owns every mode change because muting must stop the codec.
std::atomic<int> remoteRequest{-1};
// Bumped after every change or answered request so the control task reports the current mode.
std::atomic<uint32_t> modeReports{0};
Preferences settings;
// From local_config.h, if there was one. Values that came over USB and are in `settings` win.
const usbsetup::Values compiled = {GROOVE_SSID, GROOVE_WIFI_PASSWORD, GROOVE_RECEIVER, GROOVE_PORT, GROOVE_PSK};
usbsetup::Setup given(compiled);
const usbsetup::Values& values = given.values;
bool configured = false;
// The control task finds the receiver when it is not at the address of the set-up, or that has none. loop() stores where.
finder::Found found;
std::atomic<bool> moved{false};  // it was last reached there, and not at the address of the set-up
// The mic driver discards samples while no request is queued, so two buffers alternate and the next
// request is always queued before the current one fills. Requests complete in order.
Frame capture[2]{};
int queuedCaptures = 0;
int oldestCapture = 0;
uint32_t pendingAt;
uint32_t captureSequence;
// Reported in the status line: levels and sound lost because a queue was full, the slowest write and the slowest
// fingerprint of a frame.
std::atomic<uint32_t> droppedLevels{0}, droppedSounds{0}, slowestWriteMs{0}, slowestFrameUs{0};

// Updates over Wi-Fi. The control task is asked for one, networkTask() fetches it while nothing is captured, and loop() starts it.
// A new version is on trial until it has run for a minute, has the link to the receiver and heard something. Until then every
// restart goes back, and one comes after 5 minutes.
constexpr uint32_t trialMs = 5 * 60 * 1000;
constexpr uint32_t trialLeastMs = 60 * 1000;
std::atomic<bool> updateAsked{false}, onTrial{false}, linked{false}, heardSound{false};
std::atomic<uint32_t> updateReady{0};  // its number, once it is in the other slot
std::atomic<const char*> condition{*GROOVE_UPDATE_KEY ? "ready" : "fixed"};  // for the receiver, see docs/protocol.md
esp_timer_handle_t trialEnd;

void tell(const char* news) {
  condition.store(news);
  ++modeReports;
  Serial.printf("update: %s\n", news);
}

void keepSlowest(std::atomic<uint32_t>& slowest, uint32_t took) {
  if (took > slowest.load()) slowest.store(took);
}

bool known() { return *values.receiver || found.address.load(); }

// Connects to the receiver where it was the last time, or else at the other address.
bool reach(WiFiClientSecure& client) {
  const bool last = moved.load();
  for (const bool there : {last, !last}) {
    const uint32_t address = found.address.load();
    if (there ? address && client.connect(IPAddress(htonl(address)), values.port, 1500)
              : *values.receiver && client.connect(values.receiver, values.port, 1500)) {
      moved.store(there);
      return true;
    }
  }
  return false;
}

void fingerprintTask(void*) {
  static Frame frame;
  while (true) {
    if (!xQueueReceive(sounds, &frame, portMAX_DELAY)) continue;
    const int64_t start = esp_timer_get_time();
    xSemaphoreTake(lock, portMAX_DELAY);
    // Asked under the lock: a mute in between has already emptied the memory.
    if (frame.epoch == generation.load()) remembered->memory.hear(frame.sequence, frame.samples);
    xSemaphoreGive(lock);
    memset(&frame, 0, sizeof(frame));
    keepSlowest(slowestFrameUs, static_cast<uint32_t>(esp_timer_get_time() - start));
  }
}

// In pieces, so that a mute stops it in the middle.
bool send(WiFiClientSecure& client, uint32_t epoch, const uint8_t* data, size_t size) {
  const uint32_t start = millis();
  bool sent = true;
  while (sent && size) {
    const size_t piece = std::min<size_t>(size, 1024);
    sent = generation.load() == epoch && client.write(data, piece) == piece;
    data += piece;
    size -= piece;
  }
  keepSlowest(slowestWriteMs, millis() - start);
  return sent;
}

// An older receiver takes the opening for sound and never answers.
bool welcomed(WiFiClientSecure& client, uint32_t epoch) {
  if (!client.print(protocol::listening)) return false;
  const uint32_t start = millis();
  for (const char* expected = protocol::welcome; *expected;) {
    if (generation.load() != epoch || !client.connected() || millis() - start > 3000) return false;
    if (client.available() <= 0) vTaskDelay(pdMS_TO_TICKS(10));
    else if (client.read() != *expected++) return false;
  }
  return true;
}

// Whether the question is answered; not yet when the fingerprints are still behind.
bool answer(WiFiClientSecure& client, uint32_t epoch, const protocol::Question& question, uint32_t first, bool& healthy) {
  using protocol::Question;
  xSemaphoreTake(lock, portMAX_DELAY);
  const bool ready = remembered->memory.reached(first + question.last);
  const size_t size = ready ? remembered->memory.fingerprint(first + question.last, question.frames,
                                                             remembered->answer + Question::answerHead,
                                                             protocol::maxFingerprint) : 0;
  xSemaphoreGive(lock);
  if (!ready) return false;
  question.writeHead(size, remembered->answer);
  healthy = send(client, epoch, remembered->answer, Question::answerHead + size);
  memset(remembered->answer, 0, sizeof(remembered->answer));
  return true;
}

struct UpdateLink {
  WiFiClientSecure& client;
  // A hold on the button ends it: a hard mute lets nothing in.
  bool read(uint8_t* out, size_t size) {
    uint32_t last = millis();
    while (size) {
      if (mode.load() == modeHardMuted || !client.connected() || millis() - last > 15000) return false;
      const int got = client.available() > 0 ? client.read(out, size) : 0;
      if (got < 0) return false;
      if (got) last = millis();
      else vTaskDelay(pdMS_TO_TICKS(5));
      out += got;
      size -= got;
    }
    return true;
  }
};

class UpdateSlot {
 public:
  UpdateSlot() : slot_(esp_ota_get_next_update_partition(nullptr)) { mbedtls_sha256_init(&hash_); }
  ~UpdateSlot() { mbedtls_sha256_free(&hash_); }
  size_t room() const { return slot_ ? slot_->size : 0; }
  bool signedWell(const char* text, size_t size, const uint8_t* signature, size_t signatureSize) const {
    uint8_t hash[update::hashSize];
    mbedtls_pk_context key;
    mbedtls_pk_init(&key);
    const bool right = !mbedtls_sha256_ret(reinterpret_cast<const uint8_t*>(text), size, hash, 0) &&
                       !mbedtls_pk_parse_public_key(&key, reinterpret_cast<const uint8_t*>(GROOVE_UPDATE_KEY), sizeof(GROOVE_UPDATE_KEY)) &&
                       !mbedtls_pk_verify(&key, MBEDTLS_MD_SHA256, hash, sizeof(hash), signature, signatureSize);
    mbedtls_pk_free(&key);
    return right;
  }
  // Refused by ESP-IDF while this version is on trial itself.
  bool begin() { return !mbedtls_sha256_starts_ret(&hash_, 0) && esp_ota_begin(slot_, OTA_WITH_SEQUENTIAL_WRITES, &writing_) == ESP_OK; }
  bool write(const uint8_t* data, size_t size) {
    vTaskDelay(1);  // the watchdog wants to see the core idle now and then
    return !mbedtls_sha256_update_ret(&hash_, data, size) && esp_ota_write(writing_, data, size) == ESP_OK;
  }
  bool finish(const uint8_t* expected) {
    uint8_t hash[update::hashSize];
    const bool right = !mbedtls_sha256_finish_ret(&hash_, hash) && !memcmp(hash, expected, sizeof(hash));
    if (!right) drop();
    return right && esp_ota_end(writing_) == ESP_OK;
  }
  void drop() { esp_ota_abort(writing_); }

 private:
  const esp_partition_t* slot_;
  esp_ota_handle_t writing_ = 0;
  mbedtls_sha256_context hash_;
};

void fetchUpdate(WiFiClientSecure& client) {
  constexpr size_t pieceSize = 4096;
  const std::unique_ptr<uint8_t[]> piece(new (std::nothrow) uint8_t[pieceSize]);
  update::Result result = update::broken;
  uint32_t newer = 0;
  tell("installing");
  if (piece && reach(client) && client.print(update::opening)) {
    UpdateLink link{client};
    UpdateSlot slot;
    result = update::install(link, slot, piece.get(), pieceSize, newer);
  }
  client.stop();
  if (result == update::whole) updateReady.store(newer);
  else tell(result == update::refused ? "refused" : "failed");
  updateAsked.store(false);
}

void networkTask(void*) {
  WiFiClientSecure client;
  client.setPreSharedKey("groovesignal-atom", values.key);
  client.setHandshakeTimeout(3);
  while (true) {
    if (updateReady.load()) {  // loop() starts it
      vTaskDelay(pdMS_TO_TICKS(100));
      continue;
    }
    if (updateAsked.load() && WiFi.status() == WL_CONNECTED) {
      fetchUpdate(client);
      continue;
    }
    const auto epoch = generation.load();
    if (!(epoch & 1) || WiFi.status() != WL_CONNECTED || !known()) {
      vTaskDelay(pdMS_TO_TICKS(100));
      continue;
    }
    if (!reach(client)) {
      Serial.println("receiver unavailable; retrying");
      vTaskDelay(pdMS_TO_TICKS(1000));
      continue;
    }
    if (!welcomed(client, epoch)) {
      client.stop();
      if (generation.load() != epoch) continue;
      Serial.println("the receiver did not accept this microphone's version; update the receiver. Retrying");
      vTaskDelay(pdMS_TO_TICKS(5000));
      continue;
    }
    xQueueReset(levels);
    connectedGeneration.store(epoch);
    Serial.println("TLS connected");
    FrameLevels frame;
    uint32_t first = 0, sent = 0;  // numbers on this connection start at 0
    uint8_t asked[protocol::Question::size];
    size_t arrived = 0;
    bool open = false, healthy = true;
    protocol::Question question{};
    while (healthy && generation.load() == epoch && !updateAsked.load() && client.connected() && WiFi.status() == WL_CONNECTED) {
      if (xQueueReceive(levels, &frame, pdMS_TO_TICKS(40)) && frame.epoch == epoch) {
        if (!sent) first = frame.sequence;
        uint8_t packet[protocol::Levels::size];
        frame.levels.write(frame.sequence - first, packet);
        sent = frame.sequence - first + 1;
        if (!(healthy = send(client, epoch, packet, sizeof(packet)))) break;
      }
      // One question at a time; the next one waits in the connection.
      if (!open && client.available() > 0) {
        const int got = client.read(asked + arrived, sizeof(asked) - arrived);
        if (got <= 0) break;
        arrived += got;
        if (arrived < sizeof(asked)) continue;
        arrived = 0;
        question = protocol::Question::read(asked);
        open = question.sensible(sent);
        if (!open) {
          Serial.println("the receiver asked for something never heard");
          break;
        }
      }
      if (open && answer(client, epoch, question, first, healthy)) open = false;
    }
    connectedGeneration.store(0);
    client.stop();
    Serial.println("TLS disconnected");
    vTaskDelay(pdMS_TO_TICKS(200));
  }
}

const char* modeName(uint8_t value) {
  return value == modeUnmuted ? "unmuted" : value == modeHardMuted ? "hard_muted" : "muted";
}

// Tries every address of this network. Only the receiver has the key, so only there the link gets connected. Returns its
// address, or 0. Uses the control link, which is down then, so it needs no memory for another one and leaves the sound alone.
uint32_t search(WiFiClientSecure& link) {
  Serial.printf("looking for the receiver on the network of %s\n", WiFi.localIP().toString().c_str());
  finder::Addresses addresses(ntohl(WiFi.localIP()), ntohl(WiFi.subnetMask()));
  while (WiFi.status() == WL_CONNECTED) {
    uint32_t next[finder::atOnce];
    for (uint32_t& each : next) each = addresses.next();
    if (!next[0]) break;
    finder::knock(next, values.port, millis);
    for (const uint32_t each : next) {
      if (each && link.connect(IPAddress(htonl(each)), values.port, 1500)) return each;
    }
  }
  return 0;
}

// Holds an outbound link to the receiver so it can mute or unmute remotely without the Atom listening on a port.
void controlTask(void*) {
  WiFiClientSecure link;
  link.setPreSharedKey("groovesignal-atom", values.key);
  link.setHandshakeTimeout(3);
  finder::Pause pause;
  while (true) {
    if (WiFi.status() != WL_CONNECTED) {
      pause.offline();
      vTaskDelay(pdMS_TO_TICKS(500));
      continue;
    }
    uint32_t searched = 0;  // where a search got the link connected
    if (!reach(link)) {
      if (finder::canBeHere(values.receiver, ntohl(WiFi.localIP()), ntohl(WiFi.subnetMask())) && pause.due(millis(), known())) {
        searched = search(link);
        if (!searched && WiFi.status() != WL_CONNECTED) continue;  // it did not get through; the next one is not later for it
        const unsigned minutes = pause.looked(millis());
        if (!searched) Serial.printf("no receiver found; looking again in %u minutes\n", minutes);
      }
      if (!searched) {
        vTaskDelay(pdMS_TO_TICKS(5000));
        continue;
      }
    }
    Serial.println("control connected");
    char line[32];
    size_t used = 0;
    bool healthy = link.print(protocol::control) > 0;
    uint32_t reported = modeReports.load() - 1, lastSent = 0, lastHeard = millis();
    while (healthy && link.connected() && WiFi.status() == WL_CONNECTED) {
      const uint32_t reports = modeReports.load();
      if (reports != reported || millis() - lastSent > 15000) {
        reported = reports;
        lastSent = millis();
        // The two addresses are for people: Docker hides both from the receiver.
        healthy = link.printf("state %s %u %s %s %s\n", modeName(mode.load()), static_cast<unsigned>(update::number), condition.load(),
                              WiFi.localIP().toString().c_str(), link.remoteIP(link.fd()).toString().c_str()) > 0;
      }
      while (healthy && link.available() > 0) {
        const int c = link.read();
        if (c < 0) break;
        lastHeard = millis();
        if (c != '\n') {
          if (used < sizeof(line) - 1) line[used++] = static_cast<char>(c);
          continue;
        }
        line[used] = 0;
        used = 0;
        if (!strcmp(line, "unmute")) remoteRequest.store(modeUnmuted);
        else if (!strcmp(line, "mute")) remoteRequest.store(modeMuted);
        else if (!strcmp(line, "update")) updateAsked.store(*GROOVE_UPDATE_KEY && !onTrial.load() && mode.load() != modeHardMuted);
        // Else it is "ok", or a word of a later receiver.
        linked.store(true);
        pause.reached();
        if (searched) {
          const String address = IPAddress(htonl(searched)).toString();
          Serial.printf("receiver found at %s\n", address.c_str());
          if (address != values.receiver) {
            found.address.store(searched);
            moved.store(true);
          }
          searched = 0;
        }
      }
      if (millis() - lastHeard > 40000) healthy = false;
      vTaskDelay(pdMS_TO_TICKS(50));
    }
    linked.store(false);
    link.stop();
    Serial.println("control disconnected");
    vTaskDelay(pdMS_TO_TICKS(2000));
  }
}

void stopCapture() {
  M5.Mic.end();
  if (!configured) return;  // nothing was ever heard
  queuedCaptures = 0;
  oldestCapture = 0;
  ++captureSequence;  // a gap in the numbers: a frame fingerprintTask() still holds is not joined to what comes next
  memset(capture, 0, sizeof(capture));
  xQueueReset(levels);
  xQueueReset(sounds);  // only this task fills it, so it stays empty
  memset(soundsMemory, 0, sizeof(soundsMemory));
  xSemaphoreTake(lock, portMAX_DELAY);
  remembered->memory.clear();
  xSemaphoreGive(lock);
  digitalWrite(captureLed, LOW);
}

bool modeSaved() { return settings.getUChar("mode", modeMuted) == mode.load(); }

void setMode(uint8_t next, const char* source) {
  const uint8_t current = mode.load();
  if (next != current) {
    mode.store(next);
    // Saving takes a moment, so a mute stops everything first.
    if (((generation.load() & 1) != 0) != (next == modeUnmuted)) ++generation;
    if (next != modeUnmuted) stopCapture();
    Serial.printf("mode=%s source=%s\n", modeName(next), source);
  }
  // Also when it was this mode already: saving it may have failed then.
  if (!modeSaved() && !settings.putUChar("mode", next)) Serial.println("mode not saved");
  ++modeReports;
}

// Called while the button is up. A press that begins at the last moment still mutes; the rest of it can't unmute (button.h).
// Not with a mute that could not be saved: it would be gone.
void restart() {
  Serial.flush();
  M5.update();
  if (M5.BtnA.isPressed() && mode.load() == modeUnmuted) setMode(modeMuted, "button");
  if (modeSaved()) ESP.restart();
}

// After a restart. Most of the time this is the version that was there before.
void beginTrial() {
  esp_ota_img_states_t state;
  if (esp_ota_get_state_partition(esp_ota_get_running_partition(), &state) != ESP_OK || state != ESP_OTA_IMG_PENDING_VERIFY) return;
  onTrial.store(true);
  tell("trial");
  esp_timer_create_args_t end = {};
  end.callback = [](void*) { esp_restart(); };
  // Before anything that could hang. Without this end a version that does not work would stay.
  if (esp_timer_create(&end, &trialEnd) != ESP_OK || esp_timer_start_once(trialEnd, trialMs * 1000ULL) != ESP_OK) esp_restart();
}

void passTrial() {
  esp_timer_stop(trialEnd);
  if (esp_ota_mark_app_valid_cancel_rollback() != ESP_OK) ESP.restart();  // back to the version before
  onTrial.store(false);
  settings.remove("tried");
  tell("ready");
}

// Called while the button is up. The settings stay as they are, and the new version starts in the same mode.
void startUpdate(uint32_t newer) {
  if (mode.load() == modeHardMuted || !modeSaved() || !given.keep(settings) ||
      !settings.putUInt("tried", newer) || esp_ota_set_boot_partition(esp_ota_get_next_update_partition(nullptr)) != ESP_OK) {
    settings.remove("tried");
    updateReady.store(0);
    tell("failed");
    return;
  }
  Serial.printf("starting firmware %u\n", static_cast<unsigned>(newer));
  restart();
}
}

#ifndef CONFIG_BOOTLOADER_APP_ROLLBACK_ENABLE
#error "This ESP-IDF cannot go back to the version before, so there must be no updates over Wi-Fi."
#endif
// Or the Arduino core calls a new version good before it did anything.
extern "C" bool verifyRollbackLater() { return true; }

// Runs in loop(): watches the signal, scans in the background while it stays weak, and moves to a clearly
// stronger access point of the same network.
void roamIfWeak() {
  static roam::Watch watch;
  static bool scanning = false;
  if (!watch.due(millis())) return;
  if (WiFi.status() != WL_CONNECTED) {
    watch.offline();
    if (scanning && WiFi.scanComplete() != WIFI_SCAN_RUNNING) {
      WiFi.scanDelete();
      scanning = false;
    }
    return;
  }
  const int8_t rssi = WiFi.RSSI();
  if (scanning) {
    const int16_t found = WiFi.scanComplete();
    if (found == WIFI_SCAN_RUNNING) return;
    scanning = false;
    int best = -1;
    for (int i = 0; i < found; ++i) {
      if (WiFi.SSID(i) == values.name && (best < 0 || WiFi.RSSI(i) > WiFi.RSSI(best))) best = i;
    }
    const uint8_t* here = WiFi.BSSID();  // null when the Wi-Fi was lost just now
    if (best >= 0 && here && memcmp(WiFi.BSSID(best), here, 6) != 0 && WiFi.RSSI(best) >= rssi + roamBetterDb) {
      uint8_t bssid[6];
      memcpy(bssid, WiFi.BSSID(best), sizeof(bssid));
      const int32_t channel = WiFi.channel(best);
      Serial.printf("wifi roam from %s (%d dBm) to %s ch %d (%d dBm)\n", WiFi.BSSIDstr().c_str(), rssi,
                    WiFi.BSSIDstr(best).c_str(), static_cast<int>(channel), WiFi.RSSI(best));
      WiFi.scanDelete();
      // Pinned to that access point until the link is lost; the offline retry in loop() unpins it.
      WiFi.begin(values.name, values.password, channel, bssid);
    } else {
      Serial.printf("wifi roam scan: staying at %d dBm (best other %d dBm)\n", rssi, best >= 0 ? WiFi.RSSI(best) : 0);
      WiFi.scanDelete();
    }
    return;
  }
  if (!watch.look(millis(), rssi)) return;
  // Active, 100 ms per channel, this network only: the radio leaves the access point's channel briefly.
  scanning = WiFi.scanNetworks(true, false, false, 100, 0, values.name) == WIFI_SCAN_RUNNING;
}

void setup() {
  Serial.setRxBufferSize(1024);  // room for a whole set-up line
  Serial.begin(115200);
  // Explains an unexpected reboot (panic, watchdog, brownout) on the next boot's log.
  Serial.printf("reset reason %d\n", static_cast<int>(esp_reset_reason()));
  // ESP-IDF driver errors (I2S, Wi-Fi) otherwise go to UART0, which this board does not expose.
  esp_log_set_vprintf([](const char* format, va_list args) {
    char line[200];
    const int length = vsnprintf(line, sizeof(line), format, args);
    Serial.write(reinterpret_cast<const uint8_t*>(line), strnlen(line, sizeof(line)));
    return length;
  });
  esp_log_level_set("*", ESP_LOG_WARN);
  Serial.println(update::label);
  beginTrial();
  auto config = M5.config();
  // Leave internal_spk at its default: M5Unified 0.3.1 assigns the VoiceS3R mic pins only inside its speaker
  // setup. begin() only stores the speaker config; it is never started here and the amp stays off below.
  config.fallback_board = m5::board_t::board_M5AtomVoiceS3R;
  M5.begin(config);
  pinMode(ampEnable, OUTPUT);
  digitalWrite(ampEnable, LOW);
  pinMode(captureLed, OUTPUT);
  digitalWrite(captureLed, LOW);
  if (M5.getBoard() != m5::board_t::board_M5AtomVoiceS3R) {
    Serial.println("unexpected board; capture disabled");
    return;
  }
  auto mic = M5.Mic.config();
  mic.sample_rate = fingerprint::sampleRate;
  mic.input_channel = m5::input_only_left;
  M5.Mic.config(mic);
  mic = M5.Mic.config();
  Serial.printf("mic port=%d mck=%d bck=%d ws=%d din=%d stereo=%d rate=%u\n", static_cast<int>(mic.i2s_port), mic.pin_mck,
                mic.pin_bck, mic.pin_ws, mic.pin_data_in, mic.stereo, static_cast<unsigned>(mic.sample_rate));
  // The last mode survives power loss, so an unmuted Atom resumes listening and a muted one stays muted.
  settings.begin("groove", false);
  const uint8_t saved = settings.getUChar("mode", modeMuted);
  mode.store(saved <= modeHardMuted ? saved : modeMuted);
  if (mode.load() == modeUnmuted) generation.store(1);
  M5.BtnA.setHoldThresh(hardMuteHoldMs);
  Serial.printf("codec 0x18 ACK=%d; restored mode=%s\n", M5.In_I2C.scanID(0x18), modeName(mode.load()));
  if (const uint32_t tried = onTrial.load() ? 0 : settings.getUInt("tried", 0)) {
    if (tried > update::number) tell("returned");
    else settings.remove("tried");
  }
  given.load(settings);
  found.load(settings);
  if (!values.whole()) {
    Serial.println("waiting for set-up over USB");
    return;
  }
  sounds = xQueueCreateStatic(queuedSounds, sizeof(Frame), soundsMemory, &soundsQueue);
  levels = xQueueCreate(protocol::framesPerSecond, sizeof(FrameLevels));
  lock = xSemaphoreCreateMutex();
  void* place = heap_caps_calloc(1, sizeof(Remembered), MALLOC_CAP_SPIRAM);
  if (!sounds || !levels || !lock || !place) {
    Serial.println("no memory for fingerprints");
    return;
  }
  remembered = new (place) Remembered;
  WiFi.persistent(false);
  WiFi.mode(WIFI_STA);
  // Modem sleep stalls transmit between beacons, which dropped audio; the Atom runs on USB power.
  WiFi.setSleep(false);
  // For a firewall rule or a fixed address for this device in the router.
  Serial.printf("wifi mac %s\n", WiFi.macAddress().c_str());
  WiFi.setAutoReconnect(true);
  // Scan every channel and join the strongest access point of the network, not the first one heard.
  WiFi.setScanMethod(WIFI_ALL_CHANNEL_SCAN);
  WiFi.setSortMethod(WIFI_CONNECT_AP_BY_SIGNAL);
  // Association, DHCP and disconnect reasons are the only way to diagnose the radio link from the bench.
  WiFi.onEvent([](arduino_event_id_t event, arduino_event_info_t info) {
    if (event == ARDUINO_EVENT_WIFI_STA_CONNECTED) Serial.println("wifi associated");
    if (event == ARDUINO_EVENT_WIFI_STA_GOT_IP) Serial.printf("wifi ip %s\n", IPAddress(info.got_ip.ip_info.ip.addr).toString().c_str());
    if (event == ARDUINO_EVENT_WIFI_STA_LOST_IP) Serial.println("wifi lost ip");
    if (event != ARDUINO_EVENT_WIFI_STA_DISCONNECTED) return;
    Serial.printf("wifi disconnected reason=%d\n", info.wifi_sta_disconnected.reason);
    // After this reason Arduino 2.0.16 still says it is connected, and so doesn't connect again either.
    if (info.wifi_sta_disconnected.reason == WIFI_REASON_AUTH_EXPIRE && WiFi.status() == WL_CONNECTED) {
      WiFiSTAClass::_setStatus(WL_DISCONNECTED);
      WiFi.begin();
    }
  });
  WiFi.begin(values.name, values.password);
  configured = xTaskCreate(networkTask, "transport", 12288, nullptr, 1, nullptr) == pdPASS &&
               xTaskCreate(controlTask, "control", 8192, nullptr, 1, nullptr) == pdPASS &&
               xTaskCreatePinnedToCore(fingerprintTask, "fingerprint", 6144, nullptr, 1, nullptr, 1) == pdPASS;
  enableLoopWDT();
}

void loop() {
  M5.update();
  static uint32_t lastStatus;
  if (millis() - lastStatus > 10000) {
    lastStatus = millis();
    if (!modeSaved()) setMode(mode.load(), "again");
    Serial.printf("status mode=%s wifi=%d ip=%s ap=%s ch=%d rssi=%d heap=%u min_heap=%u drop_levels=%u drop_sounds=%u slowest_write_ms=%u slowest_fingerprint_ms=%u\n",
                  modeName(mode.load()), WiFi.status(), WiFi.localIP().toString().c_str(), WiFi.BSSIDstr().c_str(),
                  static_cast<int>(WiFi.channel()), WiFi.RSSI(), ESP.getFreeHeap(),
                  ESP.getMinFreeHeap(), droppedLevels.load(), droppedSounds.load(), slowestWriteMs.exchange(0),
                  slowestFrameUs.exchange(0) / 1000);
  }
  static button::Press press;
  switch (press.next(millis(), M5.BtnA.isPressed(), M5.BtnA.wasPressed(), M5.BtnA.wasHold(), M5.BtnA.wasReleased(), mode.load() == modeUnmuted)) {
    case button::mute: setMode(modeMuted, "button"); break;
    case button::hardMute: setMode(modeHardMuted, "button-hold"); break;
    case button::unmute:
      if (configured) setMode(modeUnmuted, "button");  // not before the set-up
      break;
    case button::nothing: break;
  }
  // Not while the button is down: a hold for a hard mute would not survive the restart.
  if (!M5.BtnA.isPressed()) {
    found.keep(settings);
    if (const uint32_t newer = updateReady.load()) {
      if (M5.BtnA.releasedFor(200)) startUpdate(newer);
    }
    if (given.serve(Serial, settings, mode.load(), WiFi.status() == WL_CONNECTED)) {
      delay(200);  // for the answer to get out
      restart();
    }
  }
  if (!configured) { delay(10); return; }
  if (onTrial.load() && millis() > trialLeastMs && linked.load() && (mode.load() != modeUnmuted || heardSound.load())) passTrial();
  static uint32_t lastOnline = millis(), lastWifiKick = millis();
  if (WiFi.status() == WL_CONNECTED) {
    lastOnline = lastWifiKick = millis();
  } else if (millis() - lastOnline > wifiRebootMs && !M5.BtnA.isPressed() && modeSaved()) {  // an unsaved mute would be gone
    Serial.println("wifi offline 10 min; rebooting");
    restart();
  } else if (millis() - lastWifiKick > wifiRetryMs) {
    lastWifiKick = millis();
    Serial.printf("wifi retry after %us offline\n", static_cast<unsigned>((millis() - lastOnline) / 1000));
    // Disconnect (which unsticks a refused association), then a fresh begin, which also drops any access
    // point pinned by a roam and scans every channel for the strongest.
    esp_wifi_disconnect();
    WiFi.begin(values.name, values.password);
  }
  roamIfWeak();
  const int request = remoteRequest.exchange(-1);
  if (request >= 0) {
    if (mode.load() == modeHardMuted) {
      if (request == modeUnmuted) Serial.println("remote unmute refused: hard mute");
      ++modeReports;
    } else if (request == modeUnmuted && mode.load() == modeMuted && press.refuses(millis(), M5.BtnA.isPressed())) {
      Serial.println("remote unmute refused: somebody is at the button");
      ++modeReports;
    } else {
      setMode(static_cast<uint8_t>(request), "remote");
    }
  }
  const auto epoch = generation.load();
  if (!(epoch & 1) || connectedGeneration.load() != epoch) {
    if (M5.Mic.isRunning()) stopCapture();
    delay(3);
    return;
  }
  if (!M5.Mic.isRunning()) {
    if (!M5.Mic.begin()) {
      static uint32_t lastFailure;
      if (millis() - lastFailure > 2000) {
        lastFailure = millis();
        Serial.println("codec startup failed");
      }
      delay(100);
      return;
    }
    // begin() has just written the codec's defaults, including the PGA, so the gain goes on afterwards.
    uint8_t gain = 0;
    for (int tries = 0; tries < 3 && gain != (micInputMic1 | micPgaSteps); ++tries) {
      M5.In_I2C.writeRegister8(codecAddress, micPgaRegister, micInputMic1 | micPgaSteps, 100000);
      gain = M5.In_I2C.readRegister8(codecAddress, micPgaRegister, 100000);
    }
    digitalWrite(captureLed, HIGH);
    Serial.printf("capture active; mic pga=0x%02X\n", gain);
  }
  while (queuedCaptures < 2) {
    if (!M5.Mic.record(capture[(oldestCapture + queuedCaptures) % 2].samples, samplesPerFrame)) {
      stopCapture();
      return;
    }
    if (queuedCaptures++ == 0) pendingAt = millis();
  }
  if (M5.Mic.isRecording() < static_cast<size_t>(queuedCaptures)) {
    Frame& done = capture[oldestCapture];
    done.sequence = captureSequence++;
    done.epoch = epoch;
    const FrameLevels heard{epoch, done.sequence, protocol::Levels::of(done.samples)};
    if (heard.levels.peak) heardSound.store(true);
    if (xQueueSend(levels, &heard, 0) != pdTRUE) ++droppedLevels;
    if (xQueueSend(sounds, &done, 0) != pdTRUE) ++droppedSounds;
    if (done.sequence % 25 == 0) {
      Serial.printf("peak=%d clipped=%d rssi=%d\n", heard.levels.peak, heard.levels.clipped, WiFi.RSSI());
    }
    oldestCapture = (oldestCapture + 1) % 2;
    --queuedCaptures;
    pendingAt = millis();
  } else if (millis() - pendingAt > 500) {
    Serial.println("capture stalled; restarting codec");
    stopCapture();
  }
  delay(1);
}
