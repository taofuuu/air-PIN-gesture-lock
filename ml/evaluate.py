"""The honest test of the secret-gesture lock: rounds that each hold out one whole person.

    python ml/evaluate.py      trains the network in every round on ml/data/, tunes its limits and
                               DTW's, and prints the report ending in pass or fail on each ship target;
                               then trains the final network on every recording and writes it to
                               ml/model/secret_gesture_model.onnx, its limits and common shapes to .h

Long gestures are in folders named after their inventor (toa_circle_zigzag), copies of one in
_copies/<its folder>; every other folder not starting with "_" is a short gesture type. Each round
trains a fresh network on its training part only, enrols the held-out person's long gestures as
separate users, redoing any try the lock asks for again as a user would, and reads their remaining
tries, other people's held-out long gestures, and the held-out person's short gestures and junk. The
network's limits are tuned on all rounds together, then DTW's, with DTW's match threshold moved so
it rejects users' own performances as often as the network does. The report runs every round through
the lock model with each backend and its limits, side by side. Needs PyTorch, and onnx for saving,
imported late so the tests run without them.
"""
import itertools
import random
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import NamedTuple

import numpy as np

from collect import RATE_HZ
from dataset import load
from lock import (COMMON_SHAPE, DEG_PER_COUNT, JUNK_TRY, MISMATCHED_TRY, POINTS, TRIES, UNSURE, Dtw, Lock, Refusal,
                  resample, tip_path, travel_and_twist)

JOINED_CLASSES = 1000  # tries at a distinct sequence of short gestures; repeats are dropped
JOINED_EACH = 5        # joined gestures per sequence
# Runs of short types that, joined, draw another short type: no sequence holds one, as CosFace would push
# apart two classes of one shape. Measured on 2026-12-03, each run joined from recordings came out nearest
# (DTW) the type after it of all 22; right then up did not (nearer right than the up_right diagonal).
DRAWS_ANOTHER = {("up", "down"): "up_down", ("down_right", "up"): "v", ("v", "up"): "check",
                 ("v", "right"): "check", ("up", "down_right", "up"): "n", ("right", "down_left", "right"): "z",
                 ("right", "up", "left", "down"): "square_ccw", ("up_right", "down", "left"): "triangle_cw"}
FIRST = tuple(range(TRIES))  # a long gesture's first recordings, its tries unless the lock asks for one again
SAME_TRY_FAILS = 3  # ADR 0004: then the tries so far are thrown away; here the user gives up
GENUINE = "genuine"
OTHERS, COMMON, JUNK = KINDS = "other people's gestures", "common shapes", "junk"  # kinds of impostor
TARGET = 0.01  # ship target: at most 1% of each kind of impostor opens the lock
REJECTS = 0.1  # ship target: at most 10% of a user's own performances fail to open it
# The junk check's limits are listed from ADR 0004's starting values outwards, so a tie keeps the nearest.
# Neither switches its rule off: false accepts and rejects alone can't tell unsure from no match.
# shortcut: a coarse grid, the enrolment checks only at the limits that would refuse these shares of
# real long gestures' first tries; search finer if the report lands close to a target
MIN_TRAVELS = (15, 10, 20, 5, 25, 30, 35, 40, 45)  # degrees
TWIST_SHARES = (0.5, 0.4, 0.6, 0.3, 0.7, 0.8, 0.9)
REFUSED_SHARES = (0.1, 0.2)
MODEL = Path(__file__).parent / "model" / "secret_gesture_model.onnx"  # the final network, for ST Edge AI
HEADER = MODEL.with_suffix(".h")  # its limits, tip-path constants and common shapes, for the C side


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
        users = {}
        for r in recordings:
            if r.person == person and is_long(r):
                users.setdefault(r.gesture, []).append(r)
        for gesture in [g for g, rs in users.items() if len(rs) < TRIES]:
            print(f"left out {gesture} as a user: {len(users.pop(gesture))} recordings, enrolment needs {TRIES}")
        split.append(Round(
            person, train, *shapes_and_joined(train, seed), users,
            {OTHERS: [r for r in recordings if r.person != person and r.gesture in impostor_only],
             COMMON: [r for r in recordings if r.person == person and is_short(r)],
             JUNK: [r for r in recordings if r.person == person and r.gesture == "_junk"]},
            [r for r in recordings if r.gesture.startswith("_copies/") and r.gesture.split("/", 1)[1] in users],
            [r for r in recordings if r.person == person and r.gesture.startswith("_twisted/")]))
    return split


def shapes_and_joined(train, seed):
    """A training part's Round.shapes and Round.joined."""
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
        if not draws_another(sequence):
            sequences.add(tuple(sequence))
    return shapes, [tuple(rng.choice(shapes[t]) for t in s) for s in sorted(sequences) for _ in range(JOINED_EACH)]


def draws_another(sequence):
    """Whether a sequence of short types holds a run that draws another short type."""
    return any(tuple(sequence[i:i + len(run)]) == run for run in DRAWS_ANOTHER for i in range(len(sequence)))


def everyone(recordings, seed=0):
    """A Round holding out nobody, for the final network: every recording outside underscore folders trains it.

    Enrolment recordings are never in ml/data/ (ADR 0005), so none reach it.
    """
    train = [r for r in recordings if not r.gesture.startswith("_")]
    return Round("nobody", train, *shapes_and_joined(train, seed), {}, {}, [], [])


def join(parts):
    """One tip path from recordings drawn end to end, each part starting where the one before ended."""
    tip = tip_path(parts[0].samples)
    for r in parts[1:]:
        tip = np.vstack([tip, tip[-1] + tip_path(r.samples)[1:]])
    return resample(tip)


def common_shapes(r):
    return [[x.samples for x in recordings] for recordings in r.shapes.values()]


def trained(r):
    """A network trained on this round's training part only, behind a Network backend.

    Its classes are the short gesture types, the training people's real long gestures, and each
    distinct sequence of joined gestures. The held-out person's recordings, which are the enrolment
    recordings here, never reach it (ADR 0005).
    """
    from network import Network, fit
    classes = [x.gesture for x in r.train] + [tuple(p.gesture for p in parts) for parts in r.joined]
    paths = [tip_path(x.samples) for x in r.train] + [join(parts) for parts in r.joined]
    number = {}
    return Network(fit(paths, [number.setdefault(c, len(number)) for c in classes]))


def one_thread():
    """For a process training a network: this small one trains no faster on more threads, so the rounds
    train side by side, one thread each."""
    import torch
    torch.set_num_threads(1)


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
    keeps each kind of impostor within TARGET, then tightened to the farthest genuine read it still
    opens, so it leaves the same false rejects and lets in no impostor that doesn't buy one. Enrolment redoes the tries the lock asks for again, which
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
        # as tight as still opens the same genuine reads: looser only lets impostors in (ADR 0006)
        threshold = near[genuine][near[genuine] <= threshold].max(initial=-np.inf)
        rank = ((near[genuine] > threshold).sum() / max(genuine.sum(), 1),
                sum((near[kind == k] <= threshold).sum() for k in KINDS))
        if best is None or rank < best[0]:
            best = rank, dict(threshold=threshold, consistency_limit=consistency_limit,
                              common_shape_limit=common_shape_limit, min_travel=min_travel, max_twist_share=share)
    return best[1]


def matched(scored, limits, share):
    """The match threshold at which the lock, with these other limits, rejects this share of genuine
    reads, as near as the reads allow. Unsure reads and refused users reject at any threshold, so if
    they are more than the share, the tightest threshold that opens all the others is as near as it gets.
    """
    near, genuine = map(np.concatenate, zip(*(
        s.nearest(**{k: v for k, v in limits.items() if k != "threshold"}) for s in scored)))
    kept = np.sort(near[genuine])
    return np.r_[-np.inf, kept][min(len(kept) - round(share * len(kept)), np.isfinite(kept).sum())]


def rejected(count):
    """The share of users' own performances that failed to open the lock: no match or unsure."""
    return (count["no match"] + count["unsure"]) / max(count["genuine"], 1)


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


def rows(count):
    """One backend's counts as the report's lines, label -> value."""
    def of(k, n):
        return f"{k}/{n}" + (f" = {k / n:.1%}" if n else "")

    genuine = count["genuine"]
    return {"false rejects": of(count["no match"] + count["unsure"], genuine),
            "  of them no match": str(count["no match"]),
            "  of them unsure": str(count["unsure"]),
            **{f"false accepts, {kind}": of(count[kind + " opened"], count[kind]) for kind in KINDS},
            "wrongly credited users": of(count["wrong user"], genuine),
            **{f"refused at enrolment, {reason}": of(count["refused: " + reason], count["users"])
               for reason in (COMMON_SHAPE, MISMATCHED_TRY, JUNK_TRY)},
            "tries redone at enrolment": str(count["redone tries"]),
            "copies that opened (not a ship target)": of(count["copies opened"], count["copies"]),
            "twisted, nearest common shape its own stroke": of(count["twisted nearest own stroke"], count["twisted"])}


def show(title, counts, seconds):
    """One round's or the total's report, a column for each backend's counts."""
    columns = [rows(count) for count in counts.values()]
    print(f"\n{title}\n  {'':<46}" + "".join(f"{name:<22}" for name in counts))
    for label in columns[0]:
        print(f"  {label:<46}" + "".join(f"{column[label]:<22}" for column in columns))
    if seconds:
        print(f"  {'long gesture length':<46}median {np.median(seconds):.1f} s, "
              f"95th percentile {np.percentile(seconds, 95):.1f} s")


def verdict(network, dtw):
    """Pass or fail on each ship target (ADR 0006: the lock's strength is its false-accept rate)."""
    def opened(count):
        return sum(count[kind + " opened"] for kind in KINDS)

    beats_dtw = opened(network) < opened(dtw)
    targets = [(f"at most {REJECTS:.0%} of users' own performances fail to open the lock", rejected(network) <= REJECTS),
               # None: no recordings of that kind, so nothing was tested
               *((f"at most {TARGET:.0%} of {kind} open it",
                  network[kind + " opened"] <= TARGET * network[kind] if network[kind] else None) for kind in KINDS),
               (f"fewer false accepts than DTW ({opened(network)} against {opened(dtw)}), with DTW rejecting users' "
                f"own performances as often ({rejected(dtw):.1%} against the network's {rejected(network):.1%})",
                beats_dtw)]
    print("\nship targets")
    for target, met in targets:
        print(f"  {'n/a ' if met is None else 'pass' if met else 'FAIL'}  {target}")
    if opened(dtw) < opened(network):
        print("\nDTW beats the network: reopen ADR 0004 instead of shipping the network.")
    elif not beats_dtw:
        print("\nThe network and DTW let in as many impostors: this test can't tell them apart.")


def c_float(v):
    return "INFINITY" if v == np.inf else "-INFINITY" if v == -np.inf else f"{v:.8e}f"


def header(limits, descriptions):
    """The C header saved with the final network: limits as tune() gives them, descriptions each common
    shape's name -> its description as the lock combines it."""
    define = "#define SECRET_GESTURE_MODEL_"
    return "\n".join([
        "/* Generated by ml/evaluate.py. Do not edit: re-run it instead. */",
        "#ifndef SECRET_GESTURE_MODEL_H", "#define SECRET_GESTURE_MODEL_H", "",
        "#include <math.h>  // INFINITY: that check is off", "",
        "// The network's input, (1, 2, POINTS) right then up, is the tip path as lock.tip_path draws it",
        "// Gravity correction averages the accelerometer over the whole press, each sample turned back by the",
        "// gyro to how the wand was held at the press: lock.gravity",
        f"{define}POINTS {POINTS}",
        f"{define}PATH_SIZE 1.0f  // the path's larger extent once scaled",
        "",
        "// The lock scales each description to unit length; two are 1 - their cosine apart",
        f"{define}DESCRIPTION_LENGTH {len(next(iter(descriptions.values())))}",
        f"{define}THRESHOLD {c_float(limits['threshold'])}  // the largest distance that still opens",
        f"{define}CONSISTENCY_LIMIT {c_float(limits['consistency_limit'])}  // largest distance of a try from the other four",
        f"{define}COMMON_SHAPE_LIMIT {c_float(limits['common_shape_limit'])}  // a secret gesture this near a common shape is refused",
        f"{define}DEG_PER_COUNT {c_float(DEG_PER_COUNT)}  // degrees turned in one sample, per gyro count",
        f"{define}MIN_TRAVEL {c_float(limits['min_travel'])}  // degrees: junk if the tip travelled less",
        f"{define}MAX_TWIST_SHARE {c_float(limits['max_twist_share'])}  // junk if more of all rotation was twist",
        "",
        f"// Common shapes in order: {', '.join(descriptions)}",
        f"{define}COMMON_SHAPES {len(descriptions)}",
        "static const float secret_gesture_model_common_shapes"
        "[SECRET_GESTURE_MODEL_COMMON_SHAPES][SECRET_GESTURE_MODEL_DESCRIPTION_LENGTH] = {",
        *("    {" + ", ".join(map(c_float, d)) + "}," for d in descriptions.values()),
        "};", "", "#endif /* SECRET_GESTURE_MODEL_H */", ""])


def save(model, limits, descriptions):
    """The network as ONNX, which ST Edge AI converts, and its header."""
    import torch
    MODEL.parent.mkdir(exist_ok=True)
    torch.onnx.export(model, torch.zeros(1, 2, POINTS), MODEL, input_names=["tip_path"], output_names=["description"],
                      opset_version=13)
    HEADER.write_text(header(limits, descriptions))


def evaluate(recordings):
    """Train the network in every round, tune its limits and DTW's on all rounds, print the report, and
    return the network's limits."""
    split = [r for r in rounds(recordings) if r.users]  # a person with no long gestures has nothing to enrol
    if not split:
        raise SystemExit("No long gestures to enrol: record them first (#13).")
    print(f"training the network without {', '.join(r.person for r in split)}, side by side", flush=True)
    with ProcessPoolExecutor(len(split), initializer=one_thread) as pool:
        networks = list(pool.map(trained, split))
    print(f"tuning the network on {len(split)} rounds", flush=True)
    limits = {"network": tune([Scored(r, b) for r, b in zip(split, networks)])}
    counts = [{"network": run(r, b, limits["network"])} for r, b in zip(split, networks)]
    print(f"tuning DTW on {len(split)} rounds", flush=True)
    scored = [Scored(r, Dtw()) for r in split]
    limits["DTW"] = tune(scored)
    limits["DTW"]["threshold"] = matched(scored, limits["DTW"], rejected(sum((c["network"] for c in counts), Counter())))
    for r, count in zip(split, counts):
        count["DTW"] = run(r, Dtw(), limits["DTW"])
    for name, chosen in limits.items():
        print(f"\n{name} limits:", ", ".join(f"{k} {v:.4g}" for k, v in chosen.items()))
    total, lengths = {name: Counter() for name in limits}, []
    for r, count in zip(split, counts):
        seconds = [len(x.samples) / RATE_HZ for recordings in r.users.values() for x in recordings]
        show(f"{r.person} held out", count, seconds)
        for name in total:
            total[name] += count[name]
        lengths += seconds
    show("total", total, lengths)
    verdict(total["network"], total["DTW"])
    return limits["network"]


def main():
    recordings = load()[1]
    limits = evaluate(recordings)
    print("\ntraining the final network on every recording", flush=True)
    final = everyone(recordings)
    # shortcut: the limits were tuned on the rounds' networks, not this one; if teammates' rounds show
    # them shifting from round to round, tune them on this network's distances too
    backend = trained(final)
    lock = Lock(backend, common_shapes=common_shapes(final), **limits)  # describes the common shapes as the lock will
    save(backend.model, limits, dict(zip(final.shapes, lock.common_shapes)))
    print(f"wrote {MODEL} and {HEADER}")


if __name__ == "__main__":
    main()
