"""The honest test of the secret-gesture lock: rounds that each hold out one whole person.

    python ml/evaluate.py      tunes DTW's limits on ml/data/ and prints the report

Long gestures are in folders named after their inventor (toa_circle_zigzag), copies of one in
_copies/<its folder>; every other folder not starting with "_" is a short gesture type. Each round
enrols the held-out person's long gestures as separate users and reads their other tries, other
people's held-out long gestures, and the held-out person's short gestures and junk. The limits are
tuned on all rounds together, then the report runs every round through the lock model with them.
"""
import itertools
import random
from collections import Counter
from typing import NamedTuple

import numpy as np

from collect import RATE_HZ
from dataset import load
from lock import (COMMON_SHAPE, JUNK_TRY, MISMATCHED_TRY, TRIES, UNSURE, Dtw, Lock, resample, tip_path,
                  travel_and_twist)

JOINED_CLASSES = 1000  # tries at a distinct sequence of short gestures; repeats are dropped
JOINED_EACH = 5        # joined gestures per sequence
OTHERS, COMMON, JUNK = KINDS = "other people's gestures", "common shapes", "junk"  # kinds of impostor
TARGET = 0.01  # ship target: at most 1% of each kind of impostor opens the lock
# The junk check's limits are listed from ADR 0004's starting values outwards, so a tie keeps the nearest.
# Neither switches its rule off: false accepts and rejects alone can't tell unsure from no match.
# shortcut: a coarse grid, the enrolment checks only at these shares of real long gestures refused;
# search finer if the report lands close to a target
MIN_TRAVELS = (15, 10, 20, 5, 25, 30, 35, 40, 45)  # degrees
TWIST_SHARES = (0.5, 0.4, 0.6, 0.3, 0.7, 0.8, 0.9)
REFUSED_SHARES = (0.1, 0.2)


class Round(NamedTuple):
    person: str      # held out: none of their recordings are in train
    train: list      # the other people's short gestures and long gestures not kept as impostors
    shapes: dict     # each short gesture type in train -> its recordings there: the lock's common shapes
    joined: list     # tuples of 2-4 training short-gesture recordings; a sequence of gestures is a class
    users: dict      # each of the held-out person's long gestures -> its recordings, in recording order
    impostors: dict  # OTHERS, COMMON, JUNK -> recordings that must not open the lock
    copies: list     # other people copying the held-out person's long gestures
    twisted: list    # the held-out person's twisted recordings


def is_long(r):
    return r.gesture.startswith(r.person + "_")


def is_short(r):
    return not r.gesture.startswith("_") and not is_long(r)


def rounds(recordings, seed=0):
    """One Round per person. Each of its joined gestures becomes one tip path through join()."""
    people = sorted({r.person for r in recordings})
    misfiled = [str(r.path) for r in recordings if r.gesture.split("_")[0] in people and not is_long(r)]
    if misfiled:
        raise ValueError(f"recorded by someone other than the long gesture's inventor: {', '.join(misfiled)}")
    pick, impostor_only = random.Random(seed), set()  # a random third of each person's long gestures
    for person in people:
        own = sorted({r.gesture for r in recordings if r.person == person and is_long(r)})
        impostor_only |= set(pick.sample(own, round(len(own) / 3)))
    split = []
    for person in people:
        train = [r for r in recordings if r.person != person and not r.gesture.startswith("_")
                 and r.gesture not in impostor_only]
        shapes = {}
        for r in train:
            if is_short(r):
                shapes.setdefault(r.gesture, []).append(r)
        shapes = dict(sorted(shapes.items()))
        rng, types = random.Random(seed), list(shapes)
        sequences = set()
        for _ in range(JOINED_CLASSES if len(types) > 1 else 0):
            sequence = [rng.choice(types)]
            for _ in range(rng.randint(1, 3)):  # never the same type twice running: that is one longer stroke
                sequence.append(rng.choice([t for t in types if t != sequence[-1]]))
            sequences.add(tuple(sequence))
        joined = [tuple(rng.choice(shapes[t]) for t in s) for s in sorted(sequences) for _ in range(JOINED_EACH)]
        users = {}
        for r in recordings:
            if r.person == person and is_long(r):
                users.setdefault(r.gesture, []).append(r)
        split.append(Round(
            person, train, shapes, joined, users,
            {OTHERS: [r for r in recordings if r.person != person and r.gesture in impostor_only],
             COMMON: [r for r in recordings if r.person == person and is_short(r)],
             JUNK: [r for r in recordings if r.person == person and r.gesture == "_junk"]},
            [r for r in recordings if r.gesture.startswith("_copies/") and r.gesture.split("/", 1)[1] in users],
            [r for r in recordings if r.person == person and r.gesture.startswith("_twisted/")]))
    return split


def join(parts):
    """One tip path from recordings drawn end to end, each part starting where the one before ended."""
    tip = tip_path(parts[0].samples)
    for r in parts[1:]:
        tip = np.vstack([tip, tip[-1] + tip_path(r.samples)[1:]])
    return resample(tip)


def common_shapes(r):
    return [[x.samples for x in recordings] for recordings in r.shapes.values()]


class Scores(NamedTuple):
    """What the lock's checks compare with their limits, for every enrolment and read of a round."""
    tries: np.ndarray   # (users, TRIES, 2) each enrolment try's travel and twist
    apart: np.ndarray   # (users,) how far the least consistent try is from the other four
    common: np.ndarray  # (users,) how far the secret gesture is from the nearest common shape
    reads: dict         # "genuine", OTHERS, COMMON, JUNK -> travel and twist (n, 2), distance to each user (n, users)


def score(r, backend):
    """A round's Scores, worked out the way Lock.enrol and Lock.read do, so limits can be tried without them."""
    lock = Lock(backend, np.inf, common_shapes=common_shapes(r))  # prepares the common shapes as the report's will
    combine, distance = backend.combine, backend.distance
    tries, apart, common, secrets = [], [], [], []
    for recordings in r.users.values():
        samples = [x.samples for x in recordings[:TRIES]]
        prepared = [backend.prepare(s) for s in samples]
        apart.append(max(distance(combine([p]), combine(prepared[:i] + prepared[i + 1:]))
                         for i, p in enumerate(prepared)))
        secrets.append(combine(prepared))
        common.append(min((distance(shape, secrets[-1]) for shape in lock.common_shapes), default=np.inf))
        tries.append([travel_and_twist(s) for s in samples])

    def read(recordings):
        performed = [lock.combined([x.samples]) for x in recordings]
        return (np.array([travel_and_twist(x.samples) for x in recordings]).reshape(-1, 2),
                np.array([[distance(p, s) for s in secrets] for p in performed]).reshape(-1, len(secrets)))

    genuine = [x for recordings in r.users.values() for x in recordings[TRIES:]]
    return Scores(np.array(tries).reshape(-1, TRIES, 2), np.array(apart), np.array(common),
                  {"genuine": read(genuine), **{kind: read(rs) for kind, rs in r.impostors.items()}})


def junk(travel_twist, min_travel, max_twist_share):
    """lock.is_junk for many recordings at once; the report runs the real one, so a slip here shows there."""
    travel, twist = travel_twist[..., 0], travel_twist[..., 1]
    return (travel < min_travel) | (twist > max_twist_share * (twist + travel))


def loosest(nearest):
    """The largest threshold at which at most TARGET of reads this near a secret gesture open the lock."""
    return np.nextafter(np.r_[np.sort(nearest), np.inf][int(TARGET * len(nearest))], -np.inf)


def tune(scores):
    """The lock's limits that meet every false-accept target and then leave the fewest false rejects.

    Each combination of the junk check's and enrolment's limits gets the loosest match threshold that
    keeps each kind of impostor within TARGET. A long gesture refused at enrolment opens nothing, so
    its genuine reads count against it. A read opening for the wrong user counts as opened; the
    report counts those on their own.
    shortcut: a refused enrolment is never tried again with a fresh try, so the consistency limit can
    only add false rejects and tunes to off; model the redo (ADR 0004) to tune it for real
    """
    apart = np.concatenate([s.apart for s in scores])
    common = np.concatenate([s.common for s in scores])
    best = None
    for min_travel, share, consistency_limit, common_shape_limit in itertools.product(
            MIN_TRAVELS, TWIST_SHARES, [np.inf, *np.quantile(apart, np.subtract(1, REFUSED_SHARES))],
            [-np.inf, *np.quantile(common, REFUSED_SHARES)]):
        nearest = {kind: [] for kind in scores[0].reads}  # each read's distance to the nearest enrolled user
        for s in scores:
            enrolled = ~junk(s.tries, min_travel, share).any(1) & (s.apart <= consistency_limit) \
                & (s.common > common_shape_limit)
            for kind, (travel_twist, distances) in s.reads.items():
                near = np.where(enrolled, distances, np.inf).min(1, initial=np.inf)
                near[junk(travel_twist, min_travel, share)] = np.inf  # unsure
                nearest[kind].append(near)
        nearest = {kind: np.concatenate(v) for kind, v in nearest.items()}
        threshold = min(loosest(nearest[kind]) for kind in KINDS)
        rank = (nearest["genuine"] > threshold).sum(), sum((nearest[k] <= threshold).sum() for k in KINDS)
        if best is None or rank < best[0]:
            best = rank, dict(threshold=threshold, consistency_limit=consistency_limit,
                              common_shape_limit=common_shape_limit, min_travel=min_travel, max_twist_share=share)
    return best[1]


def run(r, backend, limits):
    """What the lock model does in one round with these limits: how often each outcome happened."""
    lock = Lock(backend, common_shapes=common_shapes(r), **limits)
    count = Counter(users=len(r.users))
    for user, recordings in r.users.items():
        refusal = lock.enrol(user, [x.samples for x in recordings[:TRIES]])
        if refusal:
            count["refused: " + refusal.reason] += 1
    for user, recordings in r.users.items():
        for x in recordings[TRIES:]:
            answer = lock.read(x.samples)
            count["genuine"] += 1
            count["right user" if answer == user else "unsure" if answer is UNSURE else
                  "no match" if answer is None else "wrong user"] += 1
    for kind, recordings in (*r.impostors.items(), ("copies", r.copies)):
        count[kind] += len(recordings)
        count[kind + " opened"] += sum(lock.read(x.samples) not in (None, UNSURE) for x in recordings)
    for x in r.twisted:
        performed = lock.combined([x.samples])
        nearest = min(zip(r.shapes, lock.common_shapes), key=lambda s: backend.distance(s[1], performed))[0]
        count["twisted"] += 1
        count["twisted nearest own stroke"] += nearest == x.gesture.split("/", 1)[1]
    return count


def show(title, count, seconds):
    def of(k, n):
        return f"{k}/{n}" + (f" = {k / n:.1%}" if n else "")

    genuine = count["genuine"]
    rows = [("false rejects", f"{of(count['no match'] + count['unsure'], genuine)}"
                              f"  (no match {count['no match']}, unsure {count['unsure']})"),
            *((f"false accepts, {kind}", of(count[kind + " opened"], count[kind])) for kind in KINDS),
            ("wrongly credited users", of(count["wrong user"], genuine)),
            ("refused at enrolment", ", ".join(f"{reason} {count['refused: ' + reason]}"
                                               for reason in (COMMON_SHAPE, MISMATCHED_TRY, JUNK_TRY))
             + f", of {count['users']}"),
            ("copies that opened", of(count["copies opened"], count["copies"]) + "  (reported, not a ship target)"),
            ("twisted, nearest common shape its own stroke", of(count["twisted nearest own stroke"], count["twisted"]))]
    if seconds:
        rows.append(("long gesture length", f"median {np.median(seconds):.1f} s, "
                                            f"95th percentile {np.percentile(seconds, 95):.1f} s"))
    print(f"\n{title}")
    for label, value in rows:
        print(f"  {label:<46}{value}")


def evaluate(recordings, backend):
    """Tune the lock's limits for this backend on every round, then print the report."""
    split = [r for r in rounds(recordings) if r.users]  # a person with no long gestures has nothing to enrol
    if not split:
        raise SystemExit("No long gestures to enrol: record them first (#13).")
    scores = []
    for r in split:
        print(f"scoring the round holding out {r.person}", flush=True)
        scores.append(score(r, backend))
    limits = tune(scores)
    print("\nlimits:", ", ".join(f"{k} {v:.4g}" for k, v in limits.items()))
    total, everyone = Counter(), []
    for r in split:
        count = run(r, backend, limits)
        seconds = [len(x.samples) / RATE_HZ for recordings in r.users.values() for x in recordings]
        show(f"{r.person} held out", count, seconds)
        total += count
        everyone += seconds
    show("total", total, everyone)


if __name__ == "__main__":
    print("DTW")
    evaluate(load()[1], Dtw())
