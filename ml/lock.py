"""A model of the secret-gesture lock, with the two operations the STM32 will get: enrol and read.

Backed by DTW, which compares a recording with each user's five enrolment tries, or by the network
in network.py. A junk check runs first, so read answers unsure for junk, and enrol refuses a junk
try, a try unlike the others, or a gesture too close to a common shape.
"""
import math
from enum import Enum
from typing import NamedTuple

import numpy as np

from collect import RATE_HZ

TRIES = 5  # enrolment tries per secret gesture
POINTS = 128  # along a tip path; a 5 s gesture is 500 samples, its parts a few dozen each
DEG_PER_COUNT = 500 / 32768 / RATE_HZ  # degrees turned during one sample, per gyro count
RAD_PER_COUNT = math.radians(DEG_PER_COUNT)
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
    travel, twist = travel_and_twist(samples)
    return travel < min_travel or twist > max_twist_share * (twist + travel)


def travel_and_twist(samples):
    """How far the tip travelled and how far the wand twisted during a recording, both in degrees."""
    gyro = samples[:, 3:].astype(float)
    twist = np.abs(gyro[:, 0]).sum() * DEG_PER_COUNT
    # shortcut: gyro drift adds to travel (3.6 deg/s is 22 deg over a 6 s still press); remove the
    # gyro's offset if evaluate.py shows long still presses passing
    travel = np.linalg.norm(gyro[:, 1:], axis=1).sum() * DEG_PER_COUNT
    return travel, twist


def tip_path(samples):
    """The path the tip drew: (POINTS, 2) (right, up) points evenly spaced along it, from (0, 0).

    Takes raw counts from press to release. Speed and size are removed, and so is twist; direction,
    orientation and proportions stay. Plain arithmetic only, so the firmware can repeat it exactly.
    """
    _, ay, az = gravity(samples)
    twist = np.arctan2(ay, az)  # gravity correction: turn the wand back until gravity is z
    c, s = np.cos(twist), np.sin(twist)
    gy, gz = samples[:, 4], samples[:, 5]
    gy, gz = c * gy - s * gz, s * gy + c * gz
    # Turning about -z moves the tip right and about -y up; twist (about x) is dropped
    return resample(np.vstack([[0, 0], np.cumsum(np.c_[-gz, -gy], 0)]))


def gravity(samples):
    """Which way gravity pointed in the wand at the press, in raw counts: the accelerometer averaged over
    the whole press, each sample first turned back by the gyro to how the wand was held at the press.

    The lock gets no lead-in, and a press made while the wand is already moving puts that movement's
    push in the press's first samples: on petch's long gestures, the twist from the first 5 disagreed
    with the twist just before the press by up to 18 degrees. Over the whole press the pushes add up to
    about nothing. Plain arithmetic only, so the firmware can repeat it: the turn since the press is a
    unit quaternion (w, x, y, z).
    """
    w, x, y, z = 1.0, 0.0, 0.0, 0.0
    up = [0.0, 0.0, 0.0]
    for ax, ay, az, gx, gy, gz in samples.tolist():
        # this sample's acceleration turned back to the press: v + 2w(q x v) + 2q x (q x v)
        tx, ty, tz = 2 * (y * az - z * ay), 2 * (z * ax - x * az), 2 * (x * ay - y * ax)
        up[0] += ax + w * tx + y * tz - z * ty
        up[1] += ay + w * ty + z * tx - x * tz
        up[2] += az + w * tz + x * ty - y * tx
        # then the turn during this sample, about the gyro's axis
        rx, ry, rz = gx * RAD_PER_COUNT, gy * RAD_PER_COUNT, gz * RAD_PER_COUNT
        angle = math.sqrt(rx * rx + ry * ry + rz * rz)
        if angle:
            c, s = math.cos(angle / 2), math.sin(angle / 2) / angle
            w, x, y, z = (w * c - (x * rx + y * ry + z * rz) * s, x * c + (w * rx + y * rz - z * ry) * s,
                          y * c + (w * ry + z * rx - x * rz) * s, z * c + (w * rz + x * ry - y * rx) * s)
            norm = math.sqrt(w * w + x * x + y * y + z * z)
            w, x, y, z = w / norm, x / norm, y / norm, z / norm
    return up


def resample(tip):
    """A path of (right, up) points as POINTS points evenly spaced along it, its larger extent scaled to 1."""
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


class Dtw:
    """A backend for Lock comparing tip paths with DTW. It keeps recordings as their tip paths, and
    two sets of recordings are as far apart as the mean DTW distance between their paths, so one
    sloppy try can't decide it.
    """

    def prepare(self, samples):
        return tip_path(samples)

    def combine(self, prepared):
        return list(prepared)

    def distance(self, a, b):
        return np.mean([dtw(p, q) for p in a for q in b])


class Lock:
    """Holds at most one secret gesture per user.

    The backend turns recordings into what it compares and measures how far apart two of those are,
    with prepare(samples), combine(prepared) and distance(a, b): Dtw, or network.Network.
    Every check but the match threshold is off until given its limit, so whoever builds a lock
    states each limit it relies on. The limits are in the backend's distance and tuned on held-out
    recordings by evaluate.py.
    """

    def __init__(self, backend, threshold, consistency_limit=np.inf, common_shapes=(), common_shape_limit=-np.inf,
                 min_travel=0.0, max_twist_share=1.0):
        self.backend = backend
        self.threshold = threshold  # the largest distance that still opens
        self.consistency_limit = consistency_limit  # the largest distance of a try from the other four
        # one list of raw recordings per short gesture type an attacker tries first, and the distance
        # within which one of them makes a gesture too common
        self.common_shapes = [self.combined(recordings) for recordings in common_shapes]
        self.common_shape_limit = common_shape_limit
        self.min_travel, self.max_twist_share = min_travel, max_twist_share  # the junk check's, see is_junk
        self.secret_gestures = {}   # user -> their five tries, as the backend combined them

    def combined(self, recordings):
        return self.backend.combine([self.backend.prepare(s) for s in recordings])

    def enrol(self, user, tries):
        """Store the user's secret gesture from five tries' raw samples, replacing any earlier one.

        Returns None once stored, or a Refusal; a refused enrolment changes nothing.
        """
        if len(tries) != TRIES:
            raise ValueError(f"enrolment takes {TRIES} tries, got {len(tries)}")
        for number, samples in enumerate(tries, 1):
            if is_junk(samples, self.min_travel, self.max_twist_share):
                return Refusal(JUNK_TRY, number)
        combine, distance = self.backend.combine, self.backend.distance
        prepared = [self.backend.prepare(t) for t in tries]
        apart = [distance(combine([p]), combine(prepared[:i] + prepared[i + 1:])) for i, p in enumerate(prepared)]
        worst = int(np.argmax(apart))  # one bad try pulls the others' distances up too, but less
        if apart[worst] > self.consistency_limit:
            return Refusal(MISMATCHED_TRY, worst + 1)
        secret = combine(prepared)
        if any(distance(shape, secret) <= self.common_shape_limit for shape in self.common_shapes):
            return Refusal(COMMON_SHAPE)
        self.secret_gestures[user] = secret

    def read(self, samples):
        """The user whose secret gesture this recording is, None for no match, or UNSURE for junk.

        The nearest secret gesture wins if it is within the threshold.
        """
        if is_junk(samples, self.min_travel, self.max_twist_share):
            return UNSURE
        performed = self.combined([samples])
        apart = {user: self.backend.distance(performed, g) for user, g in self.secret_gestures.items()}
        nearest = min(apart, key=apart.get, default=None)
        return nearest if nearest is not None and apart[nearest] <= self.threshold else None
