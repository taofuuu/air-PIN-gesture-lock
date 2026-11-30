"""A model of the secret-gesture lock, with the two operations the STM32 will get: enrol and read.

Backed by DTW for now: a recording is compared with each user's five enrolment tries. A junk check
runs first, so read answers unsure for junk, and enrol refuses a junk try, a try unlike the others,
or a gesture too close to a common shape.
"""
from enum import Enum
from typing import NamedTuple

import numpy as np

from collect import RATE_HZ

TRIES = 5  # enrolment tries per secret gesture
POINTS = 128  # along a tip path; a 5 s gesture is 500 samples, its parts a few dozen each
GRAVITY_SAMPLES = 5  # the lock gets no lead-in, so gravity comes from the start of the press
DEG_PER_COUNT = 500 / 32768 / RATE_HZ  # degrees turned during one sample, per gyro count
UNSURE = Enum("Answer", "UNSURE").UNSURE  # what read answers for junk, never equal to a user; None is no match
JUNK_TRY, MISMATCHED_TRY, COMMON_SHAPE = "junk try", "mismatched try", "common shape"


class Refusal(NamedTuple):
    """Why enrol stored nothing. It never mentions another user's secret gesture."""
    reason: str                    # JUNK_TRY, MISMATCHED_TRY or COMMON_SHAPE
    try_number: int | None = None  # 1-5: the try to do again, when one try is to blame


def is_junk(samples, min_travel, max_twist_share):
    """Whether a recording is no gesture: the tip barely moved, or the wand mostly twisted.

    Junk if the tip travelled under min_travel degrees, or more than max_twist_share of all rotation
    was twist. A loop that ends where it started is not junk. Plain arithmetic only, so the firmware
    can repeat it exactly.
    """
    gyro = samples[:, 3:].astype(float)
    twist = np.abs(gyro[:, 0]).sum() * DEG_PER_COUNT
    # shortcut: gyro drift adds to travel (3.6 deg/s is 22 deg over a 6 s still press); remove the
    # gyro's offset if the junk recordings in #16 show long still presses passing
    travel = np.linalg.norm(gyro[:, 1:], axis=1).sum() * DEG_PER_COUNT
    return travel < min_travel or twist > max_twist_share * (twist + travel)


def tip_path(samples):
    """The path the tip drew: (POINTS, 2) (right, up) points evenly spaced along it, from (0, 0).

    Takes raw counts from press to release. Speed and size are removed, and so is twist; direction,
    orientation and proportions stay. Plain arithmetic only, so the firmware can repeat it exactly.
    """
    _, ay, az = samples[:GRAVITY_SAMPLES, :3].mean(0)
    twist = np.arctan2(ay, az)  # gravity correction: turn the wand back until gravity is z
    c, s = np.cos(twist), np.sin(twist)
    gy, gz = samples[:, 4], samples[:, 5]
    gy, gz = c * gy - s * gz, s * gy + c * gz
    # Turning about -z moves the tip right and about -y up; twist (about x) is dropped
    tip = np.vstack([[0, 0], np.cumsum(np.c_[-gz, -gy], 0)])
    along = np.r_[0, np.cumsum(np.linalg.norm(np.diff(tip, axis=0), axis=1))]
    at = np.linspace(0, along[-1], POINTS)
    tip = np.c_[np.interp(at, along, tip[:, 0]), np.interp(at, along, tip[:, 1])]
    extent = np.ptp(tip, 0).max()
    # the larger extent becomes 1, the same scale both ways; a tip that never moved stays at (0, 0)
    return tip / extent if extent else tip


def dtw(a, b):
    """Mean distance between two tip paths' points, once dynamic time warping has lined them up."""
    cost = np.linalg.norm(a[:, None] - b[None], axis=2)
    d = np.cumsum(cost[0])
    for c in cost[1:]:
        # d[j] = c[j] + min(previous d[j-1], previous d[j], this d[j-1]). The last term chains
        # along the row, which a running minimum over a prefix sum computes in one step.
        reach = c + np.minimum(d, np.r_[np.inf, d[:-1]])
        total = np.cumsum(c)
        d = total + np.minimum.accumulate(reach - total)
    return d[-1] / len(a)


def distance(path, paths):
    """How far a tip path is from a gesture's tries: the mean, so one sloppy try can't decide it."""
    return np.mean([dtw(path, p) for p in paths])


class Lock:
    """Holds at most one secret gesture per user.

    Every check but the match threshold is off until given its limit, so whoever builds a lock
    states each limit it relies on. The limits are tuned on held-out recordings (#16).
    """

    def __init__(self, threshold, consistency_limit=np.inf, common_shapes=(), common_shape_limit=-np.inf,
                 min_travel=0.0, max_twist_share=1.0):
        self.threshold = threshold  # the largest DTW distance that still opens
        self.consistency_limit = consistency_limit  # the largest distance of a try from the other four
        # raw recordings of the short gesture types an attacker tries first, and the distance within
        # which one of them makes a gesture too common
        self.common_shapes = [tip_path(s) for s in common_shapes]
        self.common_shape_limit = common_shape_limit
        self.min_travel, self.max_twist_share = min_travel, max_twist_share  # the junk check's, see is_junk
        self.secret_gestures = {}   # user -> tip paths of their five tries

    def enrol(self, user, tries):
        """Store the user's secret gesture from five tries' raw samples, replacing any earlier one.

        Returns None once stored, or a Refusal; a refused enrolment changes nothing.
        """
        if len(tries) != TRIES:
            raise ValueError(f"enrolment takes {TRIES} tries, got {len(tries)}")
        for number, samples in enumerate(tries, 1):
            if is_junk(samples, self.min_travel, self.max_twist_share):
                return Refusal(JUNK_TRY, number)
        paths = [tip_path(t) for t in tries]
        apart = [distance(p, paths[:i] + paths[i + 1:]) for i, p in enumerate(paths)]
        worst = int(np.argmax(apart))  # one bad try pulls the others' distances up too, but less
        if apart[worst] > self.consistency_limit:
            return Refusal(MISMATCHED_TRY, worst + 1)
        # measured as read would measure a common shape performed at the door
        if any(distance(shape, paths) <= self.common_shape_limit for shape in self.common_shapes):
            return Refusal(COMMON_SHAPE)
        self.secret_gestures[user] = paths

    def read(self, samples):
        """The user whose secret gesture this recording is, None for no match, or UNSURE for junk.

        The nearest secret gesture wins if it is within the threshold.
        """
        if is_junk(samples, self.min_travel, self.max_twist_share):
            return UNSURE
        path = tip_path(samples)
        apart = {user: distance(path, paths) for user, paths in self.secret_gestures.items()}
        nearest = min(apart, key=apart.get, default=None)
        return nearest if nearest is not None and apart[nearest] <= self.threshold else None
