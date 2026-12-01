"""The evaluation's split, on made-up recordings.

Run with:  python -m unittest discover ml
"""
import unittest
from pathlib import Path

import numpy as np

from dataset import Recording
from evaluate import OTHERS, join, rounds
from lock import tip_path
from test_lock import UP, drawn, then

PEOPLE = ("toa", "chin", "pp")
SHORT = ("up", "down", "circle_cw", "z")


def made_up(gesture, person, n):
    return [Recording(gesture, person, np.zeros((0, 6), np.int16), np.zeros((50, 6), np.int16),
                      Path(gesture, f"{person}_{i}.csv")) for i in range(n)]


def recordings():
    """Short gestures, six long gestures each, junk and twisted recordings from three people, and copies."""
    out = []
    for person in PEOPLE:
        for g in SHORT:
            out += made_up(g, person, 4)
        for i in range(6):
            out += made_up(f"{person}_long{i}", person, 8)
        out += made_up("_junk", person, 3) + made_up("_twisted/up", person, 2)
        out += made_up(f"_copies/{PEOPLE[PEOPLE.index(person) - 1]}_long0", person, 5)
    return out


class Split(unittest.TestCase):
    def test_nothing_held_out_reaches_a_training_part(self):
        split = rounds(recordings())
        self.assertEqual(sorted(r.person for r in split), sorted(PEOPLE))
        for r in split:
            impostor_only = {i.gesture for i in r.impostors[OTHERS]}
            self.assertEqual(len(impostor_only), 2 * 2, r.person)  # a third of each other person's six
            train = {i.path for i in r.train}
            self.assertTrue(train and r.joined, r.person)
            for i in r.train:
                self.assertNotEqual(i.person, r.person)
                self.assertNotIn(i.gesture, impostor_only)
                self.assertFalse(i.gesture.startswith("_"), i.gesture)
            for parts in r.joined:
                self.assertTrue(2 <= len(parts) <= 4)
                self.assertTrue({i.path for i in parts} <= train, r.person)
                self.assertTrue({i.gesture for i in parts} <= set(SHORT))
            self.assertEqual(sorted(r.users), [f"{r.person}_long{i}" for i in range(6)])

    def test_joined_parts_are_one_tip_path_as_if_drawn_in_one_go(self):
        right = np.array([[0, 0], [40, 0]])
        parts = [Recording(g, "toa", s[:0], s, Path("x.csv")) for g, s in (("up", drawn(UP, 1)), ("right", drawn(right, 1.5)))]
        np.testing.assert_allclose(join(parts), tip_path(drawn(then(UP, right), 2)), atol=0.01)


if __name__ == "__main__":
    unittest.main()
