"""The evaluation's split and what it saves, on made-up recordings.

Run with:  python -m unittest discover ml
"""
import io
import re
import unittest
from collections import Counter
from contextlib import redirect_stdout
from pathlib import Path

import numpy as np

from dataset import Recording
from evaluate import COMMON, JUNK, OTHERS, draws_another, enrol_with_redos, everyone, header, join, rounds, verdict
from lock import COMMON_SHAPE, GRAVITY_SAMPLES, JUNK_TRY, MISMATCHED_TRY, POINTS, TRIES, Refusal, tip_path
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

    def test_the_final_network_trains_on_every_gesture_but_none_from_underscore_folders(self):
        final = everyone(recordings())
        self.assertEqual(len(final.train), 3 * (4 * 4 + 6 * 8))  # every short and long gesture recording
        self.assertFalse([r.gesture for r in final.train if r.gesture.startswith("_")])
        self.assertEqual(list(final.shapes), sorted(SHORT))
        self.assertEqual(len(final.shapes["up"]), 3 * 4)
        self.assertTrue(final.joined)
        for parts in final.joined:
            self.assertTrue({p.gesture for p in parts} <= set(SHORT))

    def test_no_joined_gesture_runs_short_types_that_draw_another_one(self):
        self.assertTrue(draws_another(("circle_cw", "up", "down")))
        self.assertFalse(draws_another(("down", "up")))
        joined = [tuple(p.gesture for p in parts) for parts in everyone(recordings()).joined]
        self.assertTrue(joined)
        self.assertFalse([s for s in joined if draws_another(s)])  # up then down, among 4 types, is near certain

    def test_a_long_gesture_with_too_few_recordings_to_enrol_is_not_a_user(self):
        with redirect_stdout(io.StringIO()) as out:
            split = rounds(recordings() + made_up("toa_cut_short", "toa", TRIES - 1))
        self.assertNotIn("toa_cut_short", next(r for r in split if r.person == "toa").users)
        self.assertIn("toa_cut_short", out.getvalue())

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


class Saved(unittest.TestCase):
    def test_the_header_holds_every_limit_and_common_shape_as_c_reads_them(self):
        text = header(dict(threshold=0.25, consistency_limit=np.inf, common_shape_limit=-np.inf, min_travel=15.0,
                           max_twist_share=0.5), {"circle_cw": np.array([1.0, 0.0]), "up": np.array([0.6, 0.8])})

        def value(c):  # a C float literal or INFINITY
            return float(c.rstrip("f").replace("INFINITY", "inf"))

        defines = dict(re.findall(r"#define SECRET_GESTURE_MODEL_(\w+) (\S+)", text))
        expected = {"THRESHOLD": 0.25, "CONSISTENCY_LIMIT": np.inf, "COMMON_SHAPE_LIMIT": -np.inf, "MIN_TRAVEL": 15,
                    "MAX_TWIST_SHARE": 0.5, "GRAVITY_SAMPLES": GRAVITY_SAMPLES, "POINTS": POINTS, "PATH_SIZE": 1,
                    "COMMON_SHAPES": 2, "DESCRIPTION_LENGTH": 2}
        self.assertEqual({k: value(defines[k]) for k in expected}, expected)
        rows = re.findall(r"\{([^{}]*)\}", text)
        self.assertEqual([[value(v) for v in row.split(",")] for row in rows], [[1, 0], [0.6, 0.8]])
        self.assertIn("circle_cw, up", text)  # which row is which shape


class Verdict(unittest.TestCase):
    def test_a_kind_of_impostor_with_no_recordings_is_not_called_a_pass(self):
        count = Counter({"genuine": 10, COMMON: 100, JUNK: 50})  # nobody else recorded long gestures yet
        with redirect_stdout(io.StringIO()) as out:
            verdict(count, count)
        status = {kind: line.split()[0] for line in out.getvalue().splitlines() for kind in (OTHERS, COMMON)
                  if line.endswith(f"of {kind} open it")}
        self.assertEqual(status, {OTHERS: "n/a", COMMON: "pass"})


if __name__ == "__main__":
    unittest.main()
