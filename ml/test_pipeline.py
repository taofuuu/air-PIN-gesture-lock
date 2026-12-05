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


if __name__ == "__main__":
    unittest.main()
