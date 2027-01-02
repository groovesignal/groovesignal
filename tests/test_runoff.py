import random
import unittest

from backend.runoff import FPS, RECENT, SURE, RunOff, look

# A real record: loudness of each 40 ms in the run-off groove of side 3 of Yessongs, the microphone by the speakers.
GROOVE = [int(level) for level in """
47 49 75 46 42 45 41 44 50 44 45 40 38 45 45 46 45 76 69 66 54 40 40 47 44 44 46 45 53 40 46 42 48 52 49 48 37 45 41 45 44 48
45 49 41 41 55 60 52 39 49 47 47 45 46 44 44 39 52 45 53 48 87 48 68 53 46 39 46 44 46 44 41 46 46 43 40 49 36 45 47 44 40 39
45 38 48 44 44 37 46 73 48 44 38 50 41 42 50 40 33 44 51 44 43 45 52 93 53 70 49 42 45 54 44 44 43 42 40 52 44 41 46 42 53 46
36 45 45 42 42 45 43 49 43 47 71 47 46 42 41 36 51 40 42 47 45 41 38 47 44 46 92 61 62 46 43 45 42 42 50 40 46 45 48 44 44 52
40 46 43 42 46 45 39 45 44 45 48 42 49 81 49 47 43 46 40 39 38 47 40 39 45 45 46 41 75 72 60 58 50 38 48 47 41 52 40 46 45 59
42 36 42 47 41 43 44 42 44 41 43 42 37 48 41 49 61 49 43 41 39 38 51 38 46 46 42 42 42 46 34 89 50 69 49 41 46 41 45 48 42 37
39 51 45 42 39 40 46 43 40 49 45 43 47 39 44 45 43 39 60 44 47 41 43 41 45 45 35 48 40 45 51 39 40 43 98 52 65 40 51 40 38 38
40 48 40 52 47 43 39 41 43 47 51 38 42 49 42 38 41 42 38 39 44 69 39 41 44 42 41 45 54 38 44 38 50 38 41 46 40 96 58 58 39 47
38 44 43 36 43 43 44 41 46 43 45 44 57 50 41 47 40 45 48 42 48 39 43 38 62 42 43 41 41 44 46 40 40 44 39 46 42 44 42 72 82 67
48 45 47 44 47 48 42 44 47 45 46 46 42 47 55 44 44 41 43 36 49 41 50 39 51 45 52 63 38 44 39 44 44 47 46 44 39 40 52 38 48 45
94 54 56 43 41 44 45 47 47 47 46 47 48 43 47 38 47 52 43 43 41 48 39 43 40 42 39 39 42 85 46 37 42 37 46 42 40 40 39 44 39 45
38 45 46 81 43 59 44 50 48 42 42 44 49 38 44 41 41 43 38 50 52 40 37 39 38 42 42 41 43 44 45 40 74 40 45 41 37 44 37 36 40 43
37 41 40 45 43 52 93 44 66 42 52 47 41 40 43 50 47 50 41 47 47 39 43 60 44 38 45 41 46 44 41 48 42 43 42 78 39 44 47 42 38 49
46 41 47 48 41 42 51 50 72 75 75 51 45 55 52 46 42 48 57 41 48 54 48 44 50 58 46 43 54 51 48 42 46 49 39 51 51 58 61 51 52 44
51 52 48 46 43 51 48 46 47 49 49 90 60 66 52 54 51 38 51 45 42 45 49 52 39 42 44 38 62 43 41 47 45 49 46 41 44 39 43 39 69 51
44 49 41 50 48 50 53 44 47 45 53 43 47 42 95 48 65 56 46 47 40 50 40 43 45 39 40 40 42 41 49 65 44 42 41 55 47 39 46 56 42 44
45 72 44 42 44 39 48 43 48 40 42 48 44 41 41 46 41 97 56 71 53 44 47 39 42 40 44 41 39 42 38 45 43 44 60 43 38 45 44 40 46 42
44 44 43 43 73 45 38 43 36 41 40 42 37 39 37 42 42 37 44 60 78 59 48 46 46 44 40 44 39 43 45 45 45 44 51 39 53 39 39 40 43 44
45 43 39 43 38 43 49 75 37 43 47 41 46 41 47 37 42 40 40 46 43 48 81 46 66 55 42 49 46 46 46 42 44 39 49 45 41 44 43 71 40 42
42 49 38 39 45 42 38 43 48 64 54 53 41 41 46 50 31 46 45 47 40 44 42 47 42 89 46 67 55 46 48 41 36 43 46 47 41 50 41 43 37 40
58 40 39 41 50 39 52 39 39 48 41 46 67 46 36 43 43 41 47 48 42 43 43 37 46 36 45 45 90 67 60 45 44 44 46 41 38 39 46 41 52 41
46 40 40 50 45 45 41 51 37 41 43 46 42 37 49 63 44 40 45 39 42 44 41 39 43 41 44 46 40 48 59 77 80 56 50 37 40 47 44 40 49 38
50 39 44 40 37 75 43 49 48 44 46 45 41 45 47 40 44 40 52 46 38 42 44 44 44 44 46 42 39 40 43 39 41 89 57 65 49 44 39 37 43 47
38 41 47 42 47 50 45 41 61 39 43 35 44 53 43 48 37 50 37 45 65 55 43 42 43 42 46 40 41 43 44 43 41 45 39 44 94 52 66 46 40 38
45 40 45 40 45 38 47 47 45 43 45 72 40 45 40 44 47 41 50 42 43 38 44 69 42 43 46 42 43 47 36 43 40 48 39 40 38 41 47 89 60 57
43 42 42 44 42 41 45 40 44 51 43 44 46 39 65 38 42 40 43 40 50 40 41 37 37 47 73 50 41 40 38 40 43 37 43 39 47 43 45 43 46 63
71 57 55 40 39 45 41 44 41 48 48 44 48 43 41 40 75 53 40 40 39 44 41 45 38 37 35 41 55 62 51 40 44 42 42 39 41 41 43 45 40 41
44 40 92 52 67 48 43 43 41 39 41 51 45 44 40 48 43 45 41 70 36 43 38 42 43 39 40 40 41 41 41 64 41 49 47 42 40 49 38 48 42 42
46 42 45 47 42 87 47 60 41 46 49 38 44 48 45 46 40 39 38 40 47 38 73 39 42 38 44 45 40 37 43 40 39 43 60 49 39 41 46 42 48 41
47 40 44 39 46 43 41 44 82 50 75 54 43 47 44 40 46 44 53 40 45 44 42 40 36 70 43 44 41 47 38 40 44 40 48 34 50 66 44 43 43 35
37 46 39 40 34 47 37 43 44 43 59 76 65 59 43 46 46 40 50 38 40 45 40 44 41 43 38 68 56 39 48 41 41 40 46 44 41 41 42 47 72 41
38 42 42 42 44 39 47 41 39 41 45 38 41 94 53 76 53 52 46 47 39 47 41 38 44 42 41 44 44 42 79 46 41 39 41 47 40 40 41 44 33 41
70 50 42 38 49 40 47 47 49 34 40 42 44 42 37 52 97 42 72 55 53 47 48 43 43 40 42 39 53 43 45 43 41 95 39 42 41 46 41 40 41 42
47 39 46 71 49 43 45 45 39 48 40 46 43 41 40 45 46 39 39 88 57 52 47 46 54 51 47 55 41 40 44 67 41 41 45 43 65 44 44 41 42 49
44 37 43 39 49 48 73 44 40 47 51 42 47 45 46 42 40 46 47 44 41 64 80 60 57 56 44 51 48 45 48 42 45 39 67 44 41 38 60 51 43 45
42 48 44 44 40 40 44 40 52 63 43 40 45 42 41 48 41 43 38 40 46 47 39 48 81 50 64 45 47 39 51 42 40 43 42 45 48 51 43 44 41 53
34 44 49 42 48 43 46 37 37 40 41 66 41 47 42 46 51 48 42 37 44 41 44 42 51 37 42 89 49 73 47 65 39 44 36 42 43 49
""".split()]
# Side 4 of the same record: a soft grating and a tick, which loudness hardly shows. This is the sharpness, times ten.
GRATING = [int(level) / 10 for level in """
333 328 354 343 349 330 351 350 375 316 344 353 352 358 322 333 346 330 349 335 351 338 330 345 339 322 336 319 336 319 321
323 341 329 397 331 333 317 353 349 325 317 741 379 335 322 338 377 340 371 372 371 331 341 347 347 354 348 358 350 380 343
322 313 337 342 328 319 344 307 351 323 357 323 348 340 343 350 339 407 345 329 325 350 316 341 339 340 343 331 337 386 379
332 350 362 351 352 355 342 335 385 353 342 378 345 364 348 335 332 327 329 330 355 338 317 312 337 348 318 349 343 333 368
373 346 337 324 324 321 359 349 339 332 323 332 368 357 344 345 353 363 348 352 384 364 351 372 358 344 346 356 381 347 340
322 334 315 335 318 345 342 315 323 326 335 324 351 407 346 329 338 357 349 382 332 347 310 329 337 338 364 348 340 333 357
367 364 335 369 351 368 363 332 336 338 344 314 345 332 327 333 341 329 342 330 328 338 353 337 312 349 344 455 330 336 331
334 347 333 332 323 333 341 319 336 358 318 346 362 343 330 369 353 357 364 359 367 338 341 331 327 337 337 340 333 324 333
321 332 316 322 337 338 322 317 330 357 407 369 311 340 339 332 329 360 344 361 316 320 344 383 327 342 353 338 350 372 357
353 391 385 340 339 349 354 340 347 324 346 335 326 324 314 320 313 331 348 342 332 317 353 381 386 352 361 341 326 358 325
328 329 324 321 328 342 376 339 346 376 340 341 337 342 367 357 354 362 339 323 333 345 322 334 332 326 332 323 321 344 325
320 332 304 350 331 341 451 346 335 343 324 334 302 357 328 325 318 316 335 383 333 331 335 345 327 337 341 357 342 350 378
339 336 323 341 349 316 357 333 353 300 323 319 316 356 345 334 308 320 327 336 427 331 316 335 357 345 353 353 334 320 342
327 336 354 328 345 362 346 352 342 339 346 389 345 417 343 357 372 349 340 332 339 332 319 368 334 320 358 360 305 318 347
342 343 368 426 343 336 328 339 333 362 339 352 349 358 355 341 340 331 345 356 360 349 352 342 336 337 403 344 324 378 334
332 319 322 341 327 351 326 322 322 326 330 324 340 338 307 370 398 354 361 336 330 330 346 324 322 328 312 333 321 340 365
348 346 349 352 341 328 357 326 350 360 328 348 333 342 335 328 335 336 321 326 346 332 323 305 357 339 343 331 327 331 453
335 350 359 331 321 344 328 331 309 324 321 332 376 354 342 334 351 352 374 350 342 340 370 368 298 339 330 345 341 317 333
331 326 354 332 318 309 308 350 327 323 343 351 338 435 330 336 329 353 341 349 317 327 314 367 346 315 365 324 340 349 353
342 355 343 334 373 336 388 370 346 349 327 317 307 349 306 316 328 297 303 312 338 325 335 332 337 366 343 438 352 341 331
337 345 339 330 349 315 344 317 350 341 337 325 389 349 347 323 356 359 366 365 356 338 358 336 337 333 306 328 314 318 336
339 339 325 349 325 347 313 332 307 382 351 349 323 333 340 359 316 325 341 369 326 324 358 379 323 329 364 334 332 327 342
352 351 364 357 357 344 336 329 342 318 357 344 306 329 334 330 327 322 318 343 352 356 352 426 320 315 349 340 332 345 339
332 355 314 314 338 365 333 349 353 332 330 341 350 355 360 376 359 320 339 349 336 354 315 350 347 327 335 316 352 328 332
317 318 338 321 337 330 429 351 340 332 332 338 341 350 349 333 350 322 333 373 339 341 350 342 333 311 359 363 354 376 345
337 316 331 330 343 328 332 343 341 330 322 335 308 330 322 350 319 322 329 372 413 350 318 356 309 337 349 344 359 331 349
333 348 379 333 306 363 333 340 357 343 365 358 379 352 363 358 335 309 366 321 325 321 303 308 345 325 328 314 350 308 343
307 312 415 335 331 324 314 343 342 337 317 314 332 338 340 376 344 346 346 544 818 514 394 369 359 383 365 378 340 345 344
331 317 345 338 366 309 372 308 322 309 365 328 328 822 574 463 461 340 329 336 342 331 342 350 346 364 348 310 338 358 345
359 326 356 348 338 340 360 353 343 360 354 342 330 349 339 349 341 321 324 347 335 312 333 332 336 334 345 326 318 340 428
335 314 355 346 325 329 353 329 327 346 331 345 377 340 341 342 344 353 358 355 378 344 333 338 308 356 335 358 336 336 317
337 327 314 300 333 319 331 351 297 321 336 339 365 411 324 327 336 339 315 337 355 354 315 325 323 330 371 316 341 336 336
349 358 339 341 358 359 360 350 344 365 360 324 312 339 352 315 353 307 316 330 330 335 325 332 322 338 441 364 359 335 344
344 341 349 316 322 336 314 316 355 349 341 336 337 346 354 353 333 337 376 342 331 356 339 348 332 322 323 319 336 307 315
328 324 324 325 311 319 340 319 320 410 339 340 314 337 334 336 341 316 340 316 349 328 370 312 327 335 374 331 338 343 338
365 340 374 334 351 332 355 324 344 331 346 312 343 322 312 315 347 335 344 323 333 345 325 414 353 346 318 328 348 372 326
352 337 364 351 332 404 323 326 376 339 337 369 400 342 345 372 371 340 338 350 334 332 353 325 316 322 354 361 330 320 363
322 340 330 348 334 354 397 331 344 342 320 330 315 339 311 343 342 311 329 370 325 338 360 330 349 345 354 339 374 340 338
341 364 347 333 341 337 321 322 324 308 334 321 321 318 330 316 318 316 342 442 364 352 328 318 350 348 342 337 351 342 320
322 386 356 336 315 380 340 369 330 367 364 341 345 346 353 354 336 355 311 354 322 315 345 323 332 309 312 332 330 313 312
333 351 411 357 359 350 373 348 352 345 346 329 322 342 343 366 323 350 341 365 325 350 355 331 348 364 393 350 347 327 359
338 346 352 334 312 328 335 321 333 336 322 322 354 306 315 361 399 352 331 336 337 346 326 335 336 356 380 327 338 380 327
337 350 354 333 343 331 349 361 339 353 316 342 357 342 329 318 325 331 337 332 332 348 326 341 330 331 312 321 351 386 408
335 343 352 345 324 332 326 325 346 333 352 363 346 338 339 359 313 350 332 349 359 356 341 342 335 344 322 335 349 351 343
335 310 321 321 323 297 331 356 325 324 328 322 411 333 336 322 332 338 349 308 340 343 341 330 305 372 380 327 327 368 354
352 343 333 354 371 360 344 338 348 306 339 327 343 307 330 323 319 305 324 327 331 323 312 324 333 349 454 337 311 344 330
348 332 336 331 355 324 318 346 384 349 324 339 358 356 343 335 345 361 325 374 381 344 347 331 329 344 317 327 317 321 319
299 346 327 384 319 312 331 343 363 411 335 346 346 337 337 365 352 329 355 339 333 349 376 330 316 354 349 360 337 333 363
342 358 363 316 342 322 323 337 342 348 337 334
""".split()]


def room(seconds, seed=1):
    chance = random.Random(seed)
    return [max(5, round(chance.gauss(44, 4))) for _ in range(seconds * FPS)]


def clicks(seconds, turn, extra=12):
    return [level + extra * (i / FPS % turn < .16) for i, level in enumerate(room(seconds))]


class Rhythm(unittest.TestCase):
    def test_the_real_groove_in_every_half_minute(self):
        for start in range(0, len(GROOVE) - RECENT + 1, 5 * FPS):
            speed, turn, sure = look(GROOVE[start:start + RECENT])
            self.assertEqual(speed, "33")
            self.assertAlmostEqual(turn, 1.79, delta=.01)
            self.assertGreater(sure, 2 * SURE)

    def test_the_real_soft_grating(self):
        for start in range(0, len(GRATING) - RECENT + 1, 5 * FPS):
            speed, turn, sure = look(GRATING[start:start + RECENT])
            self.assertEqual(speed, "33")
            self.assertAlmostEqual(turn, 1.79, delta=.01)
            self.assertGreater(sure, 5)  # soft: half a minute is not always enough
        self.assertGreater(look(GRATING)[2], SURE)

    def test_a_45_and_a_turntable_that_is_a_bit_off(self):
        for speed, turn in (("45", 4 / 3), ("45", 1.32), ("33", 1.82)):
            found = look(clicks(30, turn))
            self.assertEqual(found[0], speed)
            self.assertAlmostEqual(found[1], turn, delta=.01)
            self.assertGreater(found[2], SURE)

    def test_a_soft_click_needs_two_minutes(self):
        self.assertLess(look(clicks(30, 1.8, 6))[2], SURE)
        self.assertGreater(look(clicks(120, 1.8, 6))[2], SURE)

    def test_no_turn_in_a_room_a_clock_or_a_beat(self):
        bang = room(30)
        bang[200:210] = [3000] * 10
        for heard in (room(30), bang, clicks(30, 1), clicks(30, .5), clicks(30, .6), clicks(30, .45), clicks(30, 2.1), [0] * RECENT):
            self.assertLess(look(heard)[2], SURE)


class Listening(unittest.TestCase):
    def setUp(self):
        self.said, self.time, self.sequence = [], 0, 0
        self.runoff = RunOff(lambda **fields: self.said.append(fields), lambda: self.time)

    def play(self, loudness):
        for level in loudness:
            self.time += 1 / FPS
            self.runoff.frame(self.sequence, level, 150)
            self.sequence += 1

    def test_a_side_its_groove_and_the_needle_up(self):
        self.play([4000] * 180 * FPS)
        self.assertEqual(self.said, [])
        self.play(clicks(1800, 1.79))
        self.assertEqual([e["outcome"] for e in self.said], ["heard"])
        self.assertEqual((self.said[0]["event"], self.said[0]["speed"], self.said[0]["after_side"]), ("runoff", "33", True))
        self.play(room(300))
        self.assertEqual([e["outcome"] for e in self.said], ["heard", "over"])
        self.assertAlmostEqual(self.said[1]["minutes"], 30, delta=2)

    def test_the_needle_up_is_noticed_within_half_a_minute(self):
        for turn, extra in ((1.79, 12), (1.8, 40), (4 / 3, 20)):
            with self.subTest(turn=turn, extra=extra):
                self.setUp()
                self.play(clicks(300, turn, extra) + [7000] * 5 + room(35, 2))
                self.assertEqual([e["outcome"] for e in self.said], ["heard", "over"])
                self.assertAlmostEqual(self.said[1]["minutes"], 5, delta=.2)

    def test_a_few_turns_without_the_click_do_not_end_it(self):
        heard = clicks(400, 1.8, 40)
        for start in (150, 200, 250, 300):  # 6 turns
            heard[start * FPS:start * FPS + 270] = room(11, start)[:270]
        self.play(heard)
        self.assertEqual([e["outcome"] for e in self.said], ["heard"])

    def test_a_groove_that_was_lost_goes_on(self):
        """As with a real soft one: heard for 2 minutes, lost for 12, heard again. The time counts from the start, or nobody is told."""
        self.play([4000] * 180 * FPS + clicks(150, 1.79) + room(720))
        self.assertEqual([e["outcome"] for e in self.said][:2], ["heard", "over"])
        start = self.runoff.before[0]
        self.play(clicks(150, 1.79))
        self.assertEqual((self.said[-1]["outcome"], self.runoff.since), ("heard", start))
        self.assertGreater(self.runoff.last - self.runoff.since, 840)

    def test_a_groove_after_music_or_much_later_is_a_new_one(self):
        song = lambda: self.runoff.record(dict(event="recognition", outcome="new"))
        for name, between, event in (("music", [4000] * 180 * FPS, None), ("a song", room(60), song), ("later", room(1260), None)):
            with self.subTest(name):
                self.setUp()
                self.play(clicks(150, 1.79) + room(60))
                if event:
                    event()
                self.play(between + clicks(150, 1.79))
                self.assertEqual([e["outcome"] for e in self.said if e["outcome"] != "not_heard"], ["heard", "over", "heard"])
                self.assertLess(self.runoff.last - self.runoff.since, 155)

    def test_a_groove_after_long_without_the_microphone_is_a_new_one(self):
        for away, same, jump in ((300, True, 10 ** 6), (1500, False, 10 ** 6), (1500, False, 0)):  # it counts on, or anew
            with self.subTest(away=away, jump=jump):
                self.setUp()
                self.play(clicks(150, 1.79))
                start = self.runoff.since
                self.time += away
                self.sequence += jump
                self.play(clicks(150, 1.79))
                self.assertEqual(self.runoff.since == start, same)
                self.assertEqual(self.runoff.last - self.runoff.since > 155, same)

    def test_a_song_recognized_before_the_groove_is_over_ends_it(self):
        """The needle went up a few seconds ago, and the next side is too soft for Shazam but for its first song."""
        self.play(clicks(300, 1.79) + [7000] * 5)
        self.assertIsNotNone(self.runoff.since)
        self.runoff.record(dict(event="recognition", outcome="new"))
        self.play(room(600) + clicks(150, 1.79))
        self.assertLess(self.runoff.last - self.runoff.since, 155)

    def test_another_record_ends_it(self):
        self.play(clicks(300, 1.8) + [4000] * 180 * FPS)
        self.assertEqual([e["outcome"] for e in self.said], ["heard", "over"])
        self.assertFalse(self.said[0]["after_side"])

    def test_talk_for_a_minute_does_not_end_it(self):
        self.play(clicks(300, 1.8) + [400] * 60 * FPS + clicks(300, 1.8))
        self.assertEqual([e["outcome"] for e in self.said], ["heard"])

    def test_a_side_without_a_click_says_so_once(self):
        self.play([4000] * 180 * FPS + room(600))
        self.assertEqual([e["outcome"] for e in self.said], ["not_heard"])
        self.assertLess(max(self.said[0]["scores"]), SURE)

    def test_a_short_noise_is_no_side(self):
        self.play(room(60) + [4000] * 40 * FPS + room(300))
        self.assertEqual(self.said, [])

    def test_a_recognized_song_is_no_groove(self):
        for _ in range(10):
            self.play(clicks(31, 1.8))
            self.runoff.record(dict(event="recognition", outcome="same"))
        self.assertEqual(self.said, [])
        self.play(clicks(150, 1.8))
        self.assertEqual([e["outcome"] for e in self.said], ["heard"])

    def test_a_tick_that_is_only_sharp(self):
        for i, sharp in enumerate(clicks(120, 1.8, 40)):
            self.runoff.frame(i, 44, 100 + sharp)
        self.assertEqual([(e["outcome"], e["by"]) for e in self.said], [("heard", "sharp")])

    def test_lost_frames(self):
        heard = clicks(400, 1.8)
        for i, level in enumerate(heard):
            self.time += 1 / FPS
            if i % 100 > 12:  # an eighth of them, half a second at a time
                self.runoff.frame(i, level, 150)
        self.assertEqual([e["outcome"] for e in self.said], ["heard"])
        self.runoff.frame(0, 44, 150)  # the microphone came back and counts anew
        self.assertEqual(len(self.runoff.heard), 1)


if __name__ == "__main__":
    unittest.main()
