"""A model of the secret-gesture lock, with the two operations the STM32 will get: enrol and read.

Backed by DTW for now: a recording is compared with each user's five enrolment tries.
"""
import numpy as np

POINTS = 128  # along a tip path; a 5 s gesture is 500 samples, its parts a few dozen each
GRAVITY_SAMPLES = 5  # the lock gets no lead-in, so gravity comes from the start of the press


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


class Lock:
    """Holds at most one secret gesture per user."""

    def __init__(self, threshold):
        self.threshold = threshold  # the largest DTW distance that still opens
        self.secret_gestures = {}   # user -> tip paths of their five tries

    def enrol(self, user, tries):
        """Store the user's secret gesture from five tries' raw samples, replacing any earlier one."""
        self.secret_gestures[user] = [tip_path(t) for t in tries]

    def read(self, samples):
        """The user whose secret gesture this recording is, or None for no match.

        The nearest secret gesture wins if it is within the threshold.
        """
        path = tip_path(samples)
        # the mean over the tries, so one sloppy try can't let a different gesture in by itself
        distance = {user: np.mean([dtw(path, t) for t in paths]) for user, paths in self.secret_gestures.items()}
        nearest = min(distance, key=distance.get, default=None)
        return nearest if nearest is not None and distance[nearest] <= self.threshold else None
