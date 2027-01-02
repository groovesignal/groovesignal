"""Listens for a record that still turns after its side is over: something in its run-off groove comes back once a turn, every 1.8
seconds (33 rpm) or 1.33 (45 rpm). A trial: it only writes what it hears to the log. It goes by two numbers for each 40 ms frame, how
loud it is (a thump) and how sharp (a tick or a soft grating, which the ear hears well and loudness hardly shows). The
microphone works them out. Hearing it says something, not hearing it does not: some grooves are silent."""
import time
from collections import deque
from itertools import islice
from statistics import mean, median, pstdev

FPS = 25  # frames, so loudness numbers, a second
RECENT, SPAN, EVERY = 30 * FPS, 120 * FPS, 30 * FPS  # one check looks at up to 2 minutes: a soft click needs them
QUIET = 100  # half of that is softer than this once the music is over
TURNS = {"33": 1.8, "45": 4 / 3}  # seconds a turn
OFF = [step / 2000 for step in range(-32, 33)]  # turntables run up to 1.6% too fast or slow
OTHERS = [t / 100 for t in range(95, 260, 7) if all(abs(t / 100 / turn - k) > .04 for turn in TURNS.values() for k in (.5, 1, 1.5, 2))]
SURE = 8  # how far a turn has to stand out from other rhythms; a room alone stays under about 5
STREAK = 3  # so many checks in a row
SIDE, LOST, GIVE_UP = 4, 4, 10  # checks: 2 minutes of music make a side, 2 without the click mean that it stopped, 5 that there is none
LIFTED = 8  # turns in a row without the click: the needle is up, or the click is too soft
AGAIN = 20 * 60  # seconds: heard again within that and no music between, it is the same groove. A real one was lost for 12 minutes

_places = {}


def usually(loudness, turn):
    """How loud (or sharp) it usually is at each place of a turn."""
    if turn not in _places:
        steps = round(turn * FPS)
        _places[turn] = steps, bytes(int(i / FPS / turn % 1 * steps) for i in range(SPAN))
    steps, places = _places[turn]
    found = [[] for _ in range(steps)]
    for place, level in zip(places, loudness):
        found[place].append(level)
    return [sorted(levels)[len(levels) * 2 // 5] for levels in found]  # one bang does not count, only what most turns have


def strength(loudness, turn):
    """How much louder (or sharper) it regularly is at one place of a turn than at the others."""
    usual = usually(loudness, turn)
    return max(usual[i - 2] + usual[i - 1] + usual[i] for i in range(len(usual))) / 3 - median(usual)


def around(levels, middle, turn):
    """How far the click at this frame stands out from the turn around it, and how loud that is."""
    at, half = round(middle), round(turn * FPS / 2)
    calm = median(levels[at - half:at + half])
    return max(levels[at - 3:at + 4]) - calm, calm


class Click:
    """Where in the turns the click comes, to notice soon that it does not any more. levels: as usual, start: the first one's number."""

    def __init__(self, track, levels, turn, start):
        usual = usually(levels, turn)
        place = max(range(len(usual)), key=lambda i: usual[i - 2] + usual[i - 1] + usual[i]) - 1
        self.track, self.turn, self.step, self.half = track, turn, turn * FPS, round(turn * FPS / 2)
        first, seen = (place + .5) / len(usual) * self.step, []
        while first < self.half:
            first += self.step
        while first + self.half <= len(levels):
            seen.append(around(levels, first, turn))
            first += self.step
        self.least, self.most = median(height for height, _ in seen) / 2, 2 * median(calm for _, calm in seen)
        self.next = start + first  # the frame of the next one

    def came(self, heard, end):
        """Whether the next one came, once its turn is over; None before that, and when something louder hides it. end: the newest frame's number, plus one."""
        if end < self.next + self.half + 1:
            return None
        at, self.next = self.next - (end - len(heard)), self.next + self.step
        if at < self.half + 1:
            return None
        first = int(at) - self.half - 1
        height, calm = around([levels[self.track] for levels in islice(heard, first, first + 2 * self.half + 4)], at - first, self.turn)
        return None if calm > self.most else height > self.least


def look(loudness):
    """The speed that fits best, the seconds its turn takes, and how clearly it stands out (from SURE on it is one)."""
    others = [strength(loudness, turn) for turn in OTHERS]
    usual, spread = mean(others), max(pstdev(others), .25)
    best, speed, turn = max((strength(loudness, turn * (1 + off)), speed, turn * (1 + off)) for speed, turn in TURNS.items() for off in OFF)
    if best < 1.2 * max(strength(loudness, turn / parts) for parts in (2, 3, 4)):
        return speed, turn, 0.0  # music with a beat that fits into a turn several times; a real groove was 1.5 to 2 times as strong
    return speed, turn, (best - usual) / spread


class RunOff:
    def __init__(self, report, clock=time.monotonic):
        self.report, self.clock = report, clock
        self.heard, self.expected, self.next_check = deque(maxlen=SPAN), None, 0  # (loudness, sharpness) of each frame
        self.music = self.quiet = 0  # checks in a row
        self.after_side = False
        self.scores = []  # since the music ended
        self.streak = self.missed = self.hits = self.checks = 0
        self.since = self.last = None  # when it was heard first and last, while it is
        self.before = None  # the same two of one that was lost
        self.click, self.absent = None, 0  # where it comes, and for how many turns it did not

    def record(self, fields):
        """Told of every event: a song that Shazam knows is music, however soft and steady its beat."""
        if fields.get("event") == "recognition" and fields.get("outcome") in ("new", "same"):
            self.heard.clear()
            self.played()
            self.stopped()  # first, as it keeps the groove as the one before
            self.before = None

    def played(self):
        self.music, self.streak = self.music + 1, 0
        if self.music >= SIDE:
            self.quiet = 0
            self.stopped()
            self.before = None

    def frame(self, sequence, loudness, sharpness):
        if self.since is not None and self.clock() - self.last >= AGAIN:  # that long without the microphone: it may be another record
            self.heard.clear()
            self.stopped()
            self.before, self.streak = None, 0
        lost = sequence - self.expected if self.expected is not None else 0
        if not 0 <= lost <= FPS:
            self.heard.clear()
            self.click = None
        elif lost and self.heard:
            self.heard.extend([self.heard[-1]] * lost)
        self.expected = sequence + 1
        self.heard.append((round(loudness, 1), round(sharpness, 1)))
        came = self.click and self.click.came(self.heard, self.expected)
        if came:
            self.absent, self.last = 0, self.clock()
        elif came is False:
            self.absent += 1
            if self.absent >= LIFTED:
                self.heard.clear()
                self.streak = 0
                self.stopped()
        if len(self.heard) < RECENT:
            self.next_check = 0
        elif sequence >= self.next_check:
            self.next_check = sequence + EVERY
            self.check(list(self.heard))

    def check(self, heard):
        level = median(loudness for loudness, _ in heard[-RECENT:])
        if level >= QUIET:
            self.heard = deque(heard[-FPS:], maxlen=SPAN)
            self.next_check = 0
            self.played()
            return
        if not self.quiet:
            self.after_side, self.scores = self.music >= SIDE, []
        self.quiet, self.music = self.quiet + 1, 0
        loud, sharp = map(list, zip(*heard))
        (speed, turn, sure), by = max(((look(loud), "loud"), (look(sharp), "sharp")), key=lambda found: found[0][2])
        self.scores = [*self.scores, round(sure, 1)][-GIVE_UP:]
        self.checks += 1
        if sure >= SURE:
            self.streak, self.missed, self.hits, self.last = self.streak + 1, 0, self.hits + 1, self.clock()
            if self.since is None and self.streak >= STREAK:
                self.since = self.last - (RECENT + (STREAK - 1) * EVERY) / FPS
                if self.before and self.since - self.before[1] < AGAIN:
                    self.since = self.before[0]
                self.hits = self.checks = STREAK
                self.report(event="runoff", outcome="heard", speed=speed, turn=round(turn, 3), by=by, scores=self.scores, level=round(level),
                            after_side=self.after_side, loud=loud, sharp=sharp)
            if self.since is not None and not self.absent:
                self.click = Click(by == "sharp", loud if by == "loud" else sharp, turn, self.expected - len(heard))
        else:
            self.streak, self.missed = 0, self.missed + 1
            if self.missed >= LOST:
                self.stopped()
        if self.quiet == GIVE_UP and self.after_side and self.since is None:
            self.report(event="runoff", outcome="not_heard", scores=self.scores, level=round(level), loud=loud, sharp=sharp)

    def stopped(self):
        if self.since is not None:
            self.report(event="runoff", outcome="over", minutes=round((self.last - self.since) / 60, 1), hits=self.hits, checks=self.checks)
            self.before = self.since, self.last
        self.since = self.click = None
        self.absent = 0
