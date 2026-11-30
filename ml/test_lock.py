"""What the lock model does, through enrol and read only, on made-up recordings.

Run with:  python -m unittest discover ml
"""
import unittest

import numpy as np

from collect import RATE_HZ
from lock import COMMON_SHAPE, JUNK_TRY, MISMATCHED_TRY, UNSURE, Lock, Refusal
from test_pipeline import rolled

COUNTS_PER_DEG_S = 32768 / 500  # the gyro's full scale is 500 deg/s


def drawn(corners, seconds, size=1.0, rushed=False):
    """Raw samples of the tip drawing a line through corners, (right, up) in degrees from the starting pose.

    The tip starts and stops slowly, like a real gesture, or if rushed starts slowly and speeds up to
    the end. The wand is level, so the accelerometer shows only gravity; as on the real wand, the tip
    moves up when it turns about -y and right about -z.
    """
    corners = np.asarray(corners, float) * size
    along = np.r_[0, np.cumsum(np.linalg.norm(np.diff(corners, axis=0), axis=1))]
    t = np.linspace(0, 1, round(seconds * RATE_HZ) + 1)
    at = (t**2 if rushed else 3 * t**2 - 2 * t**3) * along[-1]
    tip = np.c_[np.interp(at, along, corners[:, 0]), np.interp(at, along, corners[:, 1])]
    right, up = np.diff(tip, axis=0).T * RATE_HZ * COUNTS_PER_DEG_S
    samples = np.zeros((len(right), 6))
    samples[:, 2] = 8192  # 1 g
    samples[:, 4], samples[:, 5] = -up, -right
    assert np.abs(samples).max() < 32768, "faster than the gyro can measure"
    return samples.round().astype(np.int16)


def held_still():
    """Raw samples of a 1 s press with the wand held still: the gyro shows only a little drift."""
    samples = np.zeros((RATE_HZ, 6))
    samples[:, 2] = 8192
    samples[:, 4:] = np.array([2, -3]) * COUNTS_PER_DEG_S
    return samples.round().astype(np.int16)


def fidgeted():
    """Raw samples of the wand twisted 90 degrees to and fro over 1.5 s, while its tip wobbles about 60."""
    samples = drawn([[0, 0], [10, 10], [0, 0], [-10, 10], [0, 0]], 1.5).astype(float)
    t = np.arange(len(samples)) / len(samples)
    samples[:, 3] = 90 * 2 * np.pi / 1.5 * np.cos(2 * np.pi * t) * COUNTS_PER_DEG_S
    return samples.round().astype(np.int16)


def then(a, b):
    """Gesture a running into gesture b."""
    return np.vstack([a, a[-1] + b[1:] - b[0]])


_angles = np.linspace(0, 2 * np.pi, 25)
CIRCLE = np.c_[20 * np.sin(_angles), 20 * (1 - np.cos(_angles))]  # anticlockwise, back to the start
ZED = np.array([[0, 0], [40, 0], [0, -40], [40, -40]])
UP = np.array([[0, 0], [0, 40]])
SECRET = then(CIRCLE, ZED)
MIRRORED = SECRET * [-1, 1]
TURNED = SECRET @ [[0, 1], [-1, 0]]  # a quarter turn anticlockwise

# faster, slower, bigger, smaller and unevenly paced than the tries
PERFORMANCES = [dict(seconds=1.2), dict(seconds=5), dict(seconds=3, size=1.6), dict(seconds=3, size=0.5),
                dict(seconds=3, rushed=True)]
TIGHT = 0.05  # only performances of the same gesture are this near
ANY = np.inf  # every enrolled gesture is near enough, so the nearest is credited
JUNK = dict(min_travel=15, max_twist_share=0.5)  # the junk check's starting values from ADR 0004


def tries(gesture):
    """Five enrolment tries, each at its own speed and size."""
    return [drawn(gesture, s, size) for s, size in ((2, 1), (2.5, 1.2), (3, 0.9), (3.5, 1.1), (4, 1))]


def enrolled(threshold, **secret_gestures):
    lock = Lock(threshold)
    for user, gesture in secret_gestures.items():
        lock.enrol(user, tries(gesture))
    return lock


class ReadSecretGestures(unittest.TestCase):
    def test_nobody_enrolled_is_no_match_not_unsure(self):
        lock = Lock(ANY, **JUNK)
        for gesture in (SECRET, CIRCLE, ZED):
            self.assertIsNone(lock.read(drawn(gesture, 2)))

    def test_speed_and_size_dont_matter(self):
        lock = enrolled(TIGHT, toa=SECRET)
        for performance in PERFORMANCES:
            self.assertEqual(lock.read(drawn(SECRET, **performance)), "toa", performance)

    def test_a_twisted_wand_doesnt_matter(self):
        lock = enrolled(TIGHT, toa=SECRET)
        for degrees in (-60, 30, 90):
            for performance in PERFORMANCES:
                self.assertEqual(lock.read(rolled(drawn(SECRET, **performance), degrees)), "toa", degrees)

    def test_mirror_images_and_quarter_turns_are_different_secrets(self):
        for other in (MIRRORED, TURNED):
            lock = enrolled(ANY, toa=SECRET, chin=other)
            self.assertEqual(lock.read(drawn(SECRET, 1.5, 1.3)), "toa")
            self.assertEqual(lock.read(drawn(other, 1.5, 1.3)), "chin")

    def test_the_same_parts_in_another_order_are_different_secrets(self):
        lock = enrolled(ANY, toa=then(CIRCLE, ZED), chin=then(ZED, CIRCLE))
        self.assertEqual(lock.read(drawn(then(CIRCLE, ZED), 1.5, 1.3)), "toa")
        self.assertEqual(lock.read(drawn(then(ZED, CIRCLE), 1.5, 1.3)), "chin")

    def test_a_still_try_doesnt_stop_other_users_opening(self):
        still = np.tile([0, 0, 8192, 0, 0, 0], (100, 1)).astype(np.int16)
        lock = Lock(TIGHT)
        lock.enrol("toa", [still] + tries(SECRET)[1:])
        lock.enrol("chin", tries(ZED))
        self.assertEqual(lock.read(drawn(ZED, 2)), "chin")

    def test_enrolling_again_replaces_the_secret_gesture(self):
        lock = enrolled(TIGHT, toa=SECRET)
        lock.enrol("toa", tries(MIRRORED))
        self.assertIsNone(lock.read(drawn(SECRET, 2)))
        self.assertEqual(lock.read(drawn(MIRRORED, 2)), "toa")


class JunkAndRefusals(unittest.TestCase):
    def test_a_still_press_and_a_twist_are_unsure_but_a_loop_is_a_gesture(self):
        lock = Lock(ANY, **JUNK)
        self.assertEqual(lock.read(held_still()), UNSURE)
        self.assertEqual(lock.read(fidgeted()), UNSURE)
        self.assertIsNone(lock.read(drawn(CIRCLE, 1.5)))  # ends where it started, and is no match

    def test_a_junk_try_is_refused(self):
        lock = Lock(TIGHT, **JUNK)
        five = tries(SECRET)
        five[1] = held_still()
        self.assertEqual(lock.enrol("toa", five), Refusal(JUNK_TRY, 2))

    def test_a_try_unlike_the_others_is_refused(self):
        lock = Lock(TIGHT, consistency_limit=TIGHT)
        five = tries(SECRET)
        five[2] = drawn(ZED, 3)
        self.assertEqual(lock.enrol("toa", five), Refusal(MISMATCHED_TRY, 3))
        self.assertIsNone(lock.enrol("toa", tries(SECRET)))

    def test_a_plain_circle_or_a_single_stroke_is_refused_as_a_common_shape(self):
        lock = Lock(TIGHT, common_shapes=[drawn(CIRCLE, 1.2, 0.8), drawn(UP, 0.5)], common_shape_limit=0.1)
        self.assertEqual(lock.enrol("toa", tries(CIRCLE)), Refusal(COMMON_SHAPE))
        self.assertEqual(lock.enrol("toa", tries(UP)), Refusal(COMMON_SHAPE))
        self.assertIsNone(lock.enrol("toa", tries(SECRET)))  # a circle running into a Z is no common shape

    def test_a_gesture_close_to_another_users_is_accepted(self):
        lock = Lock(TIGHT, consistency_limit=TIGHT, common_shapes=[drawn(CIRCLE, 1.2, 0.8)], common_shape_limit=0.1)
        self.assertIsNone(lock.enrol("toa", tries(SECRET)))
        self.assertIsNone(lock.enrol("chin", [drawn(SECRET, s, 1.3) for s in (1.5, 2, 2.5, 3, 3.5)]))

    def test_a_refused_enrolment_leaves_the_secret_gestures_unchanged(self):
        lock = Lock(TIGHT, consistency_limit=TIGHT, common_shapes=[drawn(CIRCLE, 1.2, 0.8)],
                    common_shape_limit=0.1, **JUNK)
        self.assertIsNone(lock.enrol("toa", tries(SECRET)))
        junk, mismatched = tries(MIRRORED), tries(MIRRORED)
        junk[4], mismatched[4] = fidgeted(), drawn(ZED, 3)
        for refused, reason in ((junk, JUNK_TRY), (mismatched, MISMATCHED_TRY), (tries(CIRCLE), COMMON_SHAPE)):
            for user in ("toa", "chin"):
                self.assertEqual(lock.enrol(user, refused).reason, reason)
            self.assertEqual(lock.read(drawn(SECRET, 2)), "toa", reason)
            self.assertIsNone(lock.read(refused[0]), reason)  # chin was never stored

    def test_enrolment_takes_five_tries(self):
        with self.assertRaises(ValueError):
            Lock(ANY).enrol("toa", tries(SECRET)[:4])


if __name__ == "__main__":
    unittest.main()
