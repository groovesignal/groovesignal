import asyncio
import unittest

from backend.quiet import Quiet


class Receiver:
    mode, answers = "unmuted", True

    def __init__(self):
        self.commands = []

    async def command(self, name):
        self.commands.append(name)
        if self.answers:
            self.quiet.record(dict(event="mode", mode="muted"))
            self.mode = "muted"
        return dict(ok=self.answers)


class Muting(unittest.TestCase):
    def setUp(self):
        self.t, self.minutes, self.events, self.receiver = 0, 15, [], Receiver()
        self.quiet = self.receiver.quiet = Quiet(self.receiver, self, lambda **e: self.events.append(e), clock=lambda: self.t, wall=lambda: 5000)
        self.tell("unmuted")

    def get(self, name):  # the settings
        return {"mute_after": self.minutes}[name]

    def tell(self, mode):
        self.receiver.mode = mode
        self.quiet.record(dict(event="mode", mode=mode))

    def at(self, minutes):
        """What was sent to the microphone after a look at that time."""
        self.t = minutes * 60
        self.receiver.commands.clear()
        self.wait = asyncio.run(self.quiet.check())
        return self.receiver.commands

    def test_after_the_time_without_music(self):
        self.assertEqual(self.at(14.9), [])
        self.assertEqual(self.at(15), ["mute"])
        self.assertEqual((self.quiet.muted_at, self.quiet.muted_after), (5000, 15))
        self.assertEqual(self.events, [dict(event="quiet_mute", minutes=15)])
        self.assertEqual(self.at(60), [])  # once

    def test_songs_put_it_off_and_misses_do_not(self):
        for outcome, minute in (("new", 10), ("same", 20), ("candidate", 30), ("no_match", 40), ("error", 41)):
            self.at(minute)
            self.quiet.record(dict(event="recognition", outcome=outcome))
        self.assertEqual(self.at(44), [])
        self.assertEqual(self.at(45), ["mute"])

    def test_an_unmute_starts_over(self):
        self.at(15)
        self.t = 100 * 60
        self.tell("unmuted")
        self.assertIsNone(self.quiet.muted_at)
        self.assertEqual(self.at(114), [])
        self.assertEqual(self.at(115), ["mute"])

    def test_it_waits_until_someone_was_told_that_the_record_still_turns(self):
        self.quiet.wait = lambda: True
        self.assertEqual(self.at(20), [])
        self.quiet.wait = lambda: False
        self.assertEqual(self.at(21), ["mute"])

    def test_off(self):
        self.minutes = 0
        self.assertEqual(self.at(5000), [])
        self.assertIsNone(self.quiet.left())

    def test_turning_it_on_after_hours_of_quiet_does_not_mute_at_once(self):
        self.minutes = 0
        self.at(500)
        self.minutes = 5
        self.assertEqual(self.at(501), [])
        self.assertEqual(self.at(506), ["mute"])

    def test_a_mute_by_hand_is_left_alone(self):
        for mode in ("muted", "hard_muted"):
            self.tell(mode)
            self.assertEqual(self.at(500), [])
            self.assertEqual((self.quiet.muted_at, self.quiet.muted_after), (5000, None))

    def test_a_short_loss_of_the_link_does_not_start_over(self):
        self.t = 600
        self.quiet.record(dict(event="control_disconnected"))
        self.t = 630
        self.tell("unmuted")
        self.assertEqual(self.at(15), ["mute"])

    def test_a_microphone_plugged_in_again_does(self):
        self.t = 60
        self.quiet.record(dict(event="control_disconnected"))
        self.receiver.mode = None
        self.assertEqual(self.at(600), [])
        self.tell("unmuted")
        self.assertEqual(self.at(601), [])
        self.assertEqual(self.at(615), ["mute"])

    def test_no_answer_is_tried_again_later(self):
        self.receiver.answers = False
        self.assertEqual(self.at(15), ["mute"])
        self.assertEqual((self.wait, self.events, self.quiet.muting), (30, [], False))
        self.assertEqual(self.at(16), ["mute"])


if __name__ == "__main__":
    unittest.main()
