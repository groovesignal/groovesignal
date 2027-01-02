"""The log for people, on the settings page: the last events in words, all of them live, and as a file that is safe to share.
The last two have only the fields listed here: something new in the log stays out until it is added."""
import json
import os
import platform
import re
import urllib.parse

from .albums import PUBLIC

SONG = ("title", "artist", "album", "track_id", "isrc", "release_group", "first_release")
SAFE = ("provider", "offset", "seconds", "early", "likely", "art", "retry_in", "rms", "length", "mode", "command", "ok", "changed", "minutes", "speed", "turn", "by",
        "scores", "level", "after_side", "hits", "checks", "number", "condition", "percent", "gaps", "frames_expected", "buffered", "error")
SETTINGS = ("mode", "open_albums", "discs", "disc", "watch", "flip", "seasonal", "winter", "lockscreen", "mute_after", "spinning_after", "phone_on", "tuneshine_on", "receiver_covers", "hold",
            "covers_limit", "pages", "ask_password", "api", "api_control")
SHOWN = 12  # events on the page
# In the text of an error: addresses, names of this network, mail, folders of a person, and anything like a key.
PRIVATE = re.compile(r"""\b\w+://[^\s'"<>)]+ | [\w.+-]+@[\w-]+\.[\w.-]+ | \b\d{1,3}(?:\.\d{1,3}){3}\b(?::\d+)? | \b(?:[0-9a-f]{2}[:-]){5}[0-9a-f]{2}\b
    | (?<![\w:])(?:[0-9a-f]{0,4}:){2,7}[0-9a-f]{0,4}(?![\w:]) | \b[\w-]+(?:\.[\w-]+)*\.(?:local|lan|home|internal|localdomain|arpa|duckdns\.org|fritz\.box|ts\.net)\b
    | (?:/Users|/home|/root|[A-Z]:\\Users)[/\\]?[^\s'":]* | \b[0-9a-f]{24,}\b | \b[A-Za-z0-9_-]{36,}\b(?<![0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})""", re.I | re.X)


def clean(value, names=()):
    if isinstance(value, str):
        value = PRIVATE.sub("[private]", value)
        for name in names:
            value = re.sub(re.escape(name), "[private]", value, flags=re.I)
        return value
    return [clean(v, names) for v in value] if isinstance(value, list | tuple) else value


def line(event, songs=True, names=()):
    """One event: what it is, and the fields that may be seen."""
    # An album's reason and a display's outcome are the receiver's own words.
    fields = [f"{k}={json.dumps(clean(event[k], names), ensure_ascii=False)}" for k in (*(SONG if songs else ()), *SAFE) if event.get(k) is not None]
    return " ".join([str(event["event"]), *([f"[{event['outcome']}]"] if event.get("outcome") else []), *fields])


def private_names(settings):
    """The names of the addresses in the settings: they could be in the text of an error."""
    return sorted({urllib.parse.urlsplit(settings.get(name) or "").hostname for name in ("musicbrainz", "mirror", "tuneshine", "url", "phone")} - {None, "musicbrainz.org", "ntfy.sh"})


def since(events, last, settings):
    """The events after the one with this id, for the live log."""
    names = private_names(settings)
    return [{"id": e["id"], "time": e["time"], "text": line(e, names=names), "bad": e.get("outcome") == "error" or bool(e.get("error"))} for e in events if e["id"] > last]


def text(api, settings, songs=True):
    """The whole file. api: the Api, settings: a Settings."""
    status, values = api.status(), {name: settings.get(name) for name in SETTINGS}
    mic, lookups, firmware = status["microphone"], status["recognition"]["lookups"], api.receiver.firmware.view(status["microphone"]["online"]) if api.receiver else {}
    names = private_names(settings)
    values["musicbrainz"] = "public" if settings.musicbrainz == PUBLIC else "own copy"
    yes = lambda value: "yes" if value is True else "no" if value is False else ", ".join(value) if isinstance(value, list) else value
    about = {
        "Version": status["revision"] or "in development", "Runs on": f"{platform.system()} {platform.machine()}{', in Docker' if os.path.exists('/.dockerenv') else ''}",
        "Running for": f"{status['uptime'] // 60} minutes", "Memory": f"{status['memory_mb']} MB" if status["memory_mb"] else None,
        "Microphone": f"{mic['mode'] if mic['online'] else 'not connected'}, firmware {firmware.get('firmware') or 'unknown'}, {mic['network_gaps']} gaps in the connection",
        "Recognition": f"{status['recognition']['provider']}, last 24 hours: " + ", ".join(f"{n} {k.replace('_', ' ')}" for k, n in lookups["last_day_outcomes"].items()),
        "History": f"{status['history']['state']}, {status['history']['plays']} plays, {len(api.saved.list()) if api.saved else 0} saved albums",
        "Covers": f"{api.cache.total() / 1e6:.0f} MB stored" if api.cache else None}
    return "\n".join([
        "GrooveSignal log", "It has no passwords, keys, Wi-Fi details or addresses." + ("" if songs else " The songs were left out."), "Times are UTC.", "",
        *(f"{k}: {v}" for k, v in about.items() if v), "", "Settings", *(f"  {k}: {yes(v)}" for k, v in values.items()), "",
        f"Events, {len(api.hub.log)} since the receiver started or the last {api.hub.log.maxlen}", *(f"{e['time'].replace('T', ' ').rstrip('Z')} {line(e, songs, names)}" for e in api.hub.log)]) + "\n"


WORDS = {
    ("control_connected", None): "Microphone connected", ("control_disconnected", None): "Microphone disconnected",
    ("recognition", "error"): "Shazam didn't answer", ("album", "error"): "MusicBrainz didn't answer", ("display", "error"): "The Tuneshine didn't take a cover",
    ("display", "receiver_unreachable"): "The Tuneshine couldn't load a cover from this receiver", ("display", "yielded"): "Another app is using the Tuneshine",
    ("refused", None): "A microphone couldn't connect", ("lastfm", "error"): "Couldn't send songs to Last.fm", ("listenbrainz", "error"): "Couldn't send songs to ListenBrainz",
    ("firmware", "sending"): "Updating the microphone", ("backup", "restored"): "Restored a backup", ("backup", "error"): "Couldn't make or restore a backup",
    ("runoff", "heard"): "The record is still turning in its last groove", ("runoff", "over"): "The record stopped turning in its last groove",
    ("phone", "sent"): "Sent an alert to your phone", ("phone", "gone"): "A phone no longer takes alerts", ("phone", "error"): "Couldn't send an alert to your phone"}
UPDATES = {"returned": "The microphone went back to its old version", "failed": "The microphone's update didn't work"}
MODES = {"unmuted": "Microphone on", "muted": "Microphone muted", "hard_muted": "Microphone muted with its button"}


def words(event):
    """An event in words, or None when it says nothing to most people."""
    kind, outcome = event["event"], event.get("outcome")
    if kind == "recognition" and outcome in ("new", "counted"):
        return f"Heard \u201c{event['title']}\u201d by {event['artist']}"
    if kind == "album" and outcome != "error":
        return f"Found the album {event['title']}"
    if kind == "mode":
        return MODES.get(event["mode"])
    if kind == "firmware" and outcome == "microphone":
        return UPDATES.get(event.get("condition"))
    if kind == "quiet_mute":
        return f"Muted after {event['minutes']} minutes without music"
    if kind == "spinning" and outcome == "alert":
        return f"The record was left spinning for {event['minutes']} minutes"
    if kind in ("history", "cache", "saved_album", "settings", "login") and outcome == "error":
        return "Couldn't save something. Is the disk full?"
    return WORDS.get((kind, outcome))


def recent(events):
    """The last events in words, newest first; the same one again and again is there once, with how often."""
    said, album, new = [], None, []
    for event in events:  # an album is news once, not with each of its songs
        if event["event"] == "album" and event.get("outcome") != "error":
            if event["title"] == album:
                continue
            album = event["title"]
        new.append(event)
    for event in reversed(new):
        found = words(event)
        if not found:
            continue
        if said and said[-1]["text"] == found:
            said[-1]["times"] += 1
        elif len(said) == SHOWN:
            break
        else:
            said.append({"time": event["time"], "text": found, "times": 1})
    return said
