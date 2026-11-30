"""What the lock model does, through enrol and read only, on made-up recordings.

Run with:  python -m unittest discover ml
"""
import unittest

import numpy as np

from collect import RATE_HZ
from lock import Lock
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


def then(a, b):
    """Gesture a running into gesture b."""
    return np.vstack([a, a[-1] + b[1:] - b[0]])


_angles = np.linspace(0, 2 * np.pi, 25)
CIRCLE = np.c_[20 * np.sin(_angles), 20 * (1 - np.cos(_angles))]  # anticlockwise, back to the start
ZED = np.array([[0, 0], [40, 0], [0, -40], [40, -40]])
SECRET = then(CIRCLE, ZED)
MIRRORED = SECRET * [-1, 1]
TURNED = SECRET @ [[0, 1], [-1, 0]]  # a quarter turn anticlockwise

# faster, slower, bigger, smaller and unevenly paced than the tries
PERFORMANCES = [dict(seconds=1.2), dict(seconds=5), dict(seconds=3, size=1.6), dict(seconds=3, size=0.5),
                dict(seconds=3, rushed=True)]
TIGHT = 0.05  # only performances of the same gesture are this near
ANY = np.inf  # every enrolled gesture is near enough, so the nearest is credited


def tries(gesture):
    """Five enrolment tries, each at its own speed and size."""
    return [drawn(gesture, s, size) for s, size in ((2, 1), (2.5, 1.2), (3, 0.9), (3.5, 1.1), (4, 1))]


def enrolled(threshold, **secret_gestures):
    lock = Lock(threshold)
    for user, gesture in secret_gestures.items():
        lock.enrol(user, tries(gesture))
    return lock


class ReadSecretGestures(unittest.TestCase):
    def test_nobody_enrolled_is_no_match(self):
        lock = Lock(ANY)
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


if __name__ == "__main__":
    unittest.main()
