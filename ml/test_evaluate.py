"""The evaluation's split, on made-up recordings.

Run with:  python -m unittest discover ml
"""
import unittest
from pathlib import Path

import numpy as np

from dataset import Recording
from evaluate import OTHERS, enrol_with_redos, join, rounds
from lock import COMMON_SHAPE, JUNK_TRY, MISMATCHED_TRY, Refusal, tip_path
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

    def test_a_try_the_lock_asks_for_again_is_redone_with_the_next_recording(self):
        def lock(tries):  # refuses try 3 while it is recording 2 or 5
            return Refusal(MISMATCHED_TRY, 3) if tries[2] in (2, 5) else None
        self.assertEqual(enrol_with_redos(lock, 15), (None, (0, 1, 6, 3, 4)))
        self.assertEqual(enrol_with_redos(lambda tries: Refusal(JUNK_TRY, 1) if 0 in tries else None, 15),
                         (None, (5, 1, 2, 3, 4)))

    def test_enrolment_gives_up_when_the_same_try_fails_three_times_running_or_recordings_run_out(self):
        always = Refusal(MISMATCHED_TRY, 2)
        self.assertEqual(enrol_with_redos(lambda tries: always, 15), (always, (0, 6, 2, 3, 4)))
        self.assertEqual(enrol_with_redos(lambda tries: always, 6), (always, (0, 5, 2, 3, 4)))
        self.assertEqual(enrol_with_redos(lambda tries: Refusal(COMMON_SHAPE), 15), (Refusal(COMMON_SHAPE), (0, 1, 2, 3, 4)))

    def test_joined_parts_are_one_tip_path_as_if_drawn_in_one_go(self):
        right = np.array([[0, 0], [40, 0]])
        parts = [Recording(g, "toa", s[:0], s, Path("x.csv")) for g, s in (("up", drawn(UP, 1)), ("right", drawn(right, 1.5)))]
        np.testing.assert_allclose(join(parts), tip_path(drawn(then(UP, right), 2)), atol=0.01)


if __name__ == "__main__":
    unittest.main()
