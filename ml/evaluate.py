"""The honest test of the secret-gesture lock: rounds that each hold out one whole person.

    python ml/evaluate.py      tunes DTW's limits on ml/data/ and prints the report

Long gestures are in folders named after their inventor (toa_circle_zigzag), copies of one in
_copies/<its folder>; every other folder not starting with "_" is a short gesture type. Each round
enrols the held-out person's long gestures as separate users, redoing any try the lock asks for again
as a user would, and reads their remaining tries, other people's held-out long gestures, and the
held-out person's short gestures and junk. The limits are tuned on all rounds together, then the
report runs every round through the lock model with them.
"""
import itertools
import random
from collections import Counter
from typing import NamedTuple

import numpy as np

from collect import RATE_HZ
from dataset import load
from lock import (COMMON_SHAPE, JUNK_TRY, MISMATCHED_TRY, TRIES, UNSURE, Dtw, Lock, Refusal, resample, tip_path,
                  travel_and_twist)

JOINED_CLASSES = 1000  # tries at a distinct sequence of short gestures; repeats are dropped
JOINED_EACH = 5        # joined gestures per sequence
FIRST = tuple(range(TRIES))  # a long gesture's first recordings, its tries unless the lock asks for one again
SAME_TRY_FAILS = 3  # ADR 0004: then the tries so far are thrown away; here the user gives up
GENUINE = "genuine"
OTHERS, COMMON, JUNK = KINDS = "other people's gestures", "common shapes", "junk"  # kinds of impostor
TARGET = 0.01  # ship target: at most 1% of each kind of impostor opens the lock
# The junk check's limits are listed from ADR 0004's starting values outwards, so a tie keeps the nearest.
# Neither switches its rule off: false accepts and rejects alone can't tell unsure from no match.
# shortcut: a coarse grid, the enrolment checks only at the limits that would refuse these shares of
# real long gestures' first tries; search finer if the report lands close to a target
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


def enrol_with_redos(lock, available):
    """Enrol as a user would, from one long gesture's recordings in recording order.

    lock(tries) is Lock.enrol on the recordings at those indices. The first TRIES go in, and a try the
    lock refuses by number is redone with the next recording. It gives up once the same try is refused
    SAME_TRY_FAILS times running, or the available recordings run out. Returns the last refusal (None
    once stored) and the tries it ended with; the recordings after them are left for reading.
    """
    tries, streak = list(FIRST), []
    while True:
        refusal = lock(tuple(tries))
        if refusal is None or refusal.try_number is None:
            return refusal, tuple(tries)
        streak = streak + [refusal.try_number] if streak[-1:] == [refusal.try_number] else [refusal.try_number]
        redo = max(tries) + 1  # every recording before it is used up: in the tries, or refused
        if len(streak) == SAME_TRY_FAILS or redo == available:
            return refusal, tuple(tries)
        tries[refusal.try_number - 1] = redo


class Scored:
    """A round's distances as the lock works them out, each only once, so tune() can try many limits.

    Other limits leave other tries enrolled, so each number is worked out when first asked for.
    """

    def __init__(self, r, backend):
        self.backend, self.memo = backend, {}
        self.lock = Lock(backend, np.inf, common_shapes=common_shapes(r))  # prepares the common shapes as run()'s will
        self.users = list(r.users.values())
        self.prepared = [[backend.prepare(x.samples) for x in recordings] for recordings in self.users]
        self.travel_twist = [np.array([travel_and_twist(x.samples) for x in recordings]) for recordings in self.users]
        # every read: each user's recordings after the first TRIES, which redone tries may use up, then the impostors
        reads = [(GENUINE, u, i, x) for u, recordings in enumerate(self.users)
                 for i, x in enumerate(recordings) if i >= TRIES]
        reads += [(kind, -1, 0, x) for kind, recordings in r.impostors.items() for x in recordings]
        self.kind = np.array([kind for kind, _, _, _ in reads])
        self.owner = np.array([u for _, u, _, _ in reads])
        self.index = np.array([i for _, _, i, _ in reads])
        self.read_travel_twist = np.array([travel_and_twist(x.samples) for _, _, _, x in reads]).reshape(-1, 2)
        self.performed = [self.lock.combined([x.samples]) for _, _, _, x in reads]

    def once(self, key, work):
        if key not in self.memo:
            self.memo[key] = work()
        return self.memo[key]

    def secret(self, u, tries):
        return self.once(("secret", u, tries), lambda: self.backend.combine([self.prepared[u][i] for i in tries]))

    def apart(self, u, tries):
        """How far each try is from the other four, as Lock.enrol measures it."""
        def work():
            p, combine = [self.prepared[u][i] for i in tries], self.backend.combine
            return [self.backend.distance(combine([q]), combine(p[:i] + p[i + 1:])) for i, q in enumerate(p)]
        return self.once(("apart", u, tries), work)

    def common(self, u, tries):
        """How far the secret gesture from these tries is from the nearest common shape."""
        return self.once(("common", u, tries), lambda: min(
            (self.backend.distance(shape, self.secret(u, tries)) for shape in self.lock.common_shapes), default=np.inf))

    def distances(self, u, tries):
        """How far every read is from the secret gesture from these tries."""
        return self.once(("distances", u, tries), lambda: np.array(
            [self.backend.distance(p, self.secret(u, tries)) for p in self.performed]))

    def checks(self, u, min_travel, max_twist_share, consistency_limit):
        """Lock.enrol's checks that name a try, on user u's tries by index, for enrol_with_redos."""
        def check(tries):
            junk_tries = junk(self.travel_twist[u][list(tries)], min_travel, max_twist_share)
            if junk_tries.any():
                return Refusal(JUNK_TRY, int(np.argmax(junk_tries)) + 1)
            apart = self.apart(u, tries)
            worst = int(np.argmax(apart))
            return Refusal(MISMATCHED_TRY, worst + 1) if apart[worst] > consistency_limit else None
        return check

    def nearest(self, min_travel, max_twist_share, consistency_limit, common_shape_limit):
        """Each read's distance to the nearest enrolled secret gesture with these limits, inf for unsure or
        nobody enrolled, and which reads are genuine: the recordings left once enrolment is done."""
        columns, genuine = [], self.kind == GENUINE
        for u, recordings in enumerate(self.users):
            check = self.checks(u, min_travel, max_twist_share, consistency_limit)
            refusal, tries = enrol_with_redos(check, len(recordings))
            if refusal is None and self.common(u, tries) > common_shape_limit:
                columns.append(self.distances(u, tries))
            genuine &= (self.owner != u) | (self.index > max(tries))
        near = np.min(columns, 0) if columns else np.full(len(self.kind), np.inf)
        near[junk(self.read_travel_twist, min_travel, max_twist_share)] = np.inf  # unsure
        return near, genuine


def junk(travel_twist, min_travel, max_twist_share):
    """lock.is_junk for many recordings at once; the report runs the real one, so a slip here shows there."""
    travel, twist = travel_twist[..., 0], travel_twist[..., 1]
    return (travel < min_travel) | (twist > max_twist_share * (twist + travel))


def loosest(nearest):
    """The largest threshold at which at most TARGET of reads this near a secret gesture open the lock."""
    return np.nextafter(np.r_[np.sort(nearest), np.inf][int(TARGET * len(nearest))], -np.inf)


def tune(scored):
    """The lock's limits that meet every false-accept target and then leave the fewest false rejects.

    Each combination of the junk check's and enrolment's limits gets the loosest match threshold that
    keeps each kind of impostor within TARGET. Enrolment redoes the tries the lock asks for again, which
    uses up recordings, so false rejects count as a share of the reads left. A long gesture refused at
    enrolment opens nothing, so its reads count against it. A read opening for the wrong user counts
    as opened; the report counts those on their own.
    """
    users = [(s, u) for s in scored for u in range(len(s.users))]
    first_apart = [max(s.apart(u, FIRST)) for s, u in users]
    first_common = [s.common(u, FIRST) for s, u in users]
    best = None
    for min_travel, share, consistency_limit, common_shape_limit in itertools.product(
            MIN_TRAVELS, TWIST_SHARES, [np.inf, *np.quantile(first_apart, np.subtract(1, REFUSED_SHARES))],
            [-np.inf, *np.quantile(first_common, REFUSED_SHARES)]):
        near, genuine = map(np.concatenate, zip(*(
            s.nearest(min_travel, share, consistency_limit, common_shape_limit) for s in scored)))
        kind = np.concatenate([s.kind for s in scored])
        threshold = min(loosest(near[kind == k]) for k in KINDS)
        rank = ((near[genuine] > threshold).sum() / max(genuine.sum(), 1),
                sum((near[kind == k] <= threshold).sum() for k in KINDS))
        if best is None or rank < best[0]:
            best = rank, dict(threshold=threshold, consistency_limit=consistency_limit,
                              common_shape_limit=common_shape_limit, min_travel=min_travel, max_twist_share=share)
    return best[1]


def run(r, backend, limits):
    """What the lock model does in one round with these limits: how often each outcome happened."""
    lock = Lock(backend, common_shapes=common_shapes(r), **limits)
    count, first_read = Counter(users=len(r.users)), {}
    for user, recordings in r.users.items():
        refusal, tries = enrol_with_redos(lambda t: lock.enrol(user, [recordings[i].samples for i in t]),
                                          len(recordings))
        first_read[user] = max(tries) + 1
        count["redone tries"] += first_read[user] - TRIES
        if refusal:
            count["refused: " + refusal.reason] += 1
    for user, recordings in r.users.items():
        for x in recordings[first_read[user]:]:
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
            ("tries redone at enrolment", str(count["redone tries"])),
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
    print(f"tuning on {len(split)} rounds", flush=True)
    limits = tune([Scored(r, backend) for r in split])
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
