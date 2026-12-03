"""Run with:  python -m unittest discover ml"""
import tempfile
import unittest
from collections import Counter
from pathlib import Path

import numpy as np

from check_recordings import compare, dtw_many
from collect import asked, recordings, save, wrong_way
from dataset import Recording, load, read
from lock import POINTS, dtw
from train import GRAVITY_SAMPLES, MAX_SAMPLES, one_movement, preprocess


def line(btn, v=0):
    return f"{v},{v},8192,{v},{v},{v},{btn}\r\n"


class SplitStream(unittest.TestCase):
    def test_cuts_press_to_release_with_lead_in(self):
        stream = (["WHO_AM_I = 0x68\r\n"] + [line(0, v) for v in range(7)] + ["12,3\r\n"]
                  + [line(1, 10), line(1, 11), line(1, 12), line(0)]
                  + [line(0, 20), line(0, 21), line(1, 30), line(1, 31), line(0)])
        first, second = recordings(stream)
        self.assertEqual([r[0] for r in first], [2, 3, 4, 5, 6, 10, 11, 12])
        # Lead-in restarts after each release, so it never holds samples from the previous gesture
        self.assertEqual([r[0] for r in second], [20, 21, 30, 31])

    def test_button_stuck_down_stops_with_a_hint(self):
        with self.assertRaises(SystemExit):
            list(recordings(line(1) for _ in range(2000)))


class AskTakes(unittest.TestCase):
    def test_paces_share_a_gesture_evenly(self):
        # up is listed twice, as a top-up run does; _copies follow the original's pace
        takes = asked(["up", "_copies/toa_x", "up"], 3)
        self.assertEqual(Counter(takes), {("up", "quick"): 2, ("up", "natural"): 2, ("up", "slow"): 2,
                                          ("_copies/toa_x", ""): 3})

    def test_warns_when_a_take_goes_round_the_other_way(self):
        # The tip moves right by -gz and up by -gy, so this draws a counter-clockwise circle
        ccw = [[0, 0, 8192, 0, 0, 0, 0]] * 5 + [[0, 0, 8192, 0, round(-3000 * np.cos(a)), round(3000 * np.sin(a)), 1]
                                                for a in np.linspace(0, 2 * np.pi, 100)]
        self.assertFalse(wrong_way("circle_ccw", ccw))
        self.assertTrue(wrong_way("square_cw", ccw))
        self.assertFalse(wrong_way("figure8", ccw))


class CheckRecordings(unittest.TestCase):
    def test_flags_misfiled_and_unlike_recordings(self):
        # Recordings as points on a line, so distance is the gap: the fifth "a" is far off,
        # and the last "b" sits among the a's
        at = np.array([0, 0.1, 0.2, 0.3, 1.0, 5, 5.1, 5.2, 0.15])
        D = np.abs(at[:, None] - at[None])
        np.fill_diagonal(D, np.nan)
        looks_like, unlike = compare(D, list("aaaaabbbb"), list(range(9)))
        self.assertEqual(looks_like, list("aaaaabbba"))
        self.assertLess(unlike[0], 2.5)
        self.assertGreater(unlike[4], 2.5)

    def test_compares_many_paths_as_lock_does(self):
        a, *others = np.random.default_rng(0).random((4, POINTS, 2))
        np.testing.assert_allclose(dtw_many(a, np.array(others)), [dtw(a, b) for b in others])


class LoadData(unittest.TestCase):
    def test_round_trip_and_eval_folders(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp)
            take = [[0, 0, 8192, 0, 0, 0, 0]] * 5 + [[1, 2, 3, 4, 5, 6, 1]] * 40
            save(take, "up", "toa", data)
            save(take, "down", "chin", data)
            save(take, "_junk", "toa", data)
            save(take, "_twisted/up", "toa", data)
            classes, recs = load(data)
        self.assertEqual(classes, ["down", "up"])
        self.assertEqual(sorted(r.gesture for r in recs), ["_junk", "_twisted/up", "down", "up"])
        up = next(r for r in recs if r.gesture == "up")
        self.assertEqual((up.person, up.lead_in.shape, up.samples.shape), ("toa", (5, 6), (40, 6)))
        np.testing.assert_array_equal(up.samples[0], [1, 2, 3, 4, 5, 6])

    def test_rejects_btn_out_of_order(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = save([[0] * 6 + [1], [0] * 6 + [0]], "up", "toa", Path(tmp))
            with self.assertRaises(ValueError):
                read(path, Path(tmp))


def rolled(rows, degrees):
    """Rows of raw counts as the sensor would read them with the wand twisted by degrees."""
    c, s = np.cos(np.radians(degrees)), np.sin(np.radians(degrees))
    out = rows.astype(float)
    for y, z in ((1, 2), (4, 5)):  # accel, then gyro
        out[:, y], out[:, z] = c * rows[:, y] + s * rows[:, z], c * rows[:, z] - s * rows[:, y]
    return out.round().astype(np.int16)


class Preprocess(unittest.TestCase):
    samples = np.random.default_rng(0).integers(-9000, 9000, (60, 6)).astype(np.int16)
    samples[:GRAVITY_SAMPLES] = [300, 0, 8192, 0, 0, 0]  # the hold starts with the wand still

    def rec(self, samples):
        return Recording("up", "toa", samples[:0], samples, Path("x.csv"))

    def test_undoes_twist_in_either_direction(self):
        straight = preprocess(self.rec(self.samples))
        for degrees in (-70, 45, 90):
            np.testing.assert_allclose(preprocess(self.rec(rolled(self.samples, degrees))), straight, atol=1e-3)

    def test_scales_and_pads_to_the_recording_buffer(self):
        x = preprocess(self.rec(self.samples))
        self.assertEqual(x.shape, (6, MAX_SAMPLES))
        np.testing.assert_allclose(x[:, 0], self.samples[0] / 32768)
        self.assertFalse(x[:, 60:].any())

    def test_keeps_the_first_2_s_of_a_longer_hold_as_gesture_c_does(self):
        long = np.tile(self.samples, (600 // len(self.samples) + 1, 1))[:600]  # 6 s at 100 Hz
        np.testing.assert_array_equal(preprocess(self.rec(long)), preprocess(self.rec(long[:MAX_SAMPLES])))


class OneMovement(unittest.TestCase):
    def check(self, gz_deg_per_s, expected):
        """gz_deg_per_s holds one 0.1 s stretch of rotation per entry."""
        x = np.zeros((1, 6, MAX_SAMPLES), np.float32)
        x[0, 5, :10 * len(gz_deg_per_s)] = np.repeat(gz_deg_per_s, 10) / 500
        self.assertEqual(one_movement(x)[0], expected)

    def test_a_stroke_passes(self):
        self.check([300, 100], True)   # 40 degrees, one way

    def test_a_wiggle_fails(self):
        self.check([300, -100, 300, -200], False)  # travels 90 degrees, ends 30 from the start

    def test_a_still_press_fails(self):
        self.check([20, 20, 20], False)  # sensor drift: straight, but only 6 degrees


if __name__ == "__main__":
    unittest.main()
