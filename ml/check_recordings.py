"""Check one person's recordings after a session, and draw them, to find the ones to delete.

    python ml/check_recordings.py --person toa                        all of toa's gesture folders
    python ml/check_recordings.py --person toa --gestures toa_x check  only these, still compared with all of toa's

Compares the person's recordings in every gesture folder not starting with "_" by the DTW distance
between their tip paths (about 1.5 minutes for 700 recordings), and lists each recording that
    looks like another gesture:      its 3 most similar recordings are all in other folders
    is unlike the rest of its folder: even the most similar one in its folder is over 2.5x as far as
                                     usual there, so it was perhaps drawn differently
    is junk:                         by ADR 0004's starting limits, so the lock would answer unsure
    is clipped:                      over 15 samples at the gyro's limit, enough to bend the tip path
    went the wrong way round:        a _cw or _ccw gesture drawn in the other direction
It then opens a picture of each folder's tip paths, flagged ones red, with the most similar
recording from any other folder dashed. Whether a flagged recording is wrong is the performer's call.
"""
import argparse
import tempfile
import webbrowser
from collections import Counter
from pathlib import Path

import numpy as np

from collect import RATE_HZ, wrong_way
from dataset import load
from evaluate import MIN_TRAVELS, TWIST_SHARES
from lock import is_junk, tip_path

# Nearest recordings rather than a folder's mean: folders recorded at varied pace, size and starting
# point are spread out, so a mean flagged 146 of toa's 687 recordings on 2026-12-01 by shape, these 25
NEAREST = 3
UNLIKE = 2.5  # times the folder's median distance from a recording to the most similar one in its folder
MAX_CLIPPED = 15  # samples; a simulation on 2026-12-01 found up to 15 harmless, 35 as bad as another recording
GYRO_LIMIT = 32767


def dtw_many(a, paths):
    """lock.dtw from tip path a to each of paths, (k, POINTS, 2), all at once: the same recurrence,
    with every path in a row of the arrays, as one comparison at a time takes minutes."""
    def cost(point):
        return np.linalg.norm(paths - point, axis=2)

    d = np.cumsum(cost(a[0]), axis=1)
    for point in a[1:]:
        c = cost(point)
        reach = c + np.minimum(d, np.c_[np.full(len(paths), np.inf), d[:, :-1]])
        total = np.cumsum(c, axis=1)
        d = total + np.minimum.accumulate(reach - total, axis=1)
    return d[:, -1] / len(a)


def compare(D, labels, rows):
    """For each recording in rows: the folder it looks like, and how unlike the rest of its own it is.

    D holds the distances between recordings, filled at least in rows. A recording looks like its own
    folder if one of its NEAREST most similar recordings is in it, else like the folder most of them are
    in. How unlike its folder it is: the distance to the most similar recording in its folder, as a
    multiple of the median of that over the folder's recordings in rows.
    """
    labels = np.asarray(labels)
    looks_like, own = [], {}
    for i in rows:
        d = np.where(np.isnan(D[i]), np.inf, D[i])
        near = labels[np.argsort(d)[:NEAREST]]
        looks_like.append(labels[i] if labels[i] in near else Counter(near).most_common(1)[0][0])
        same = labels == labels[i]
        same[i] = False
        own[i] = d[same].min() if same.any() else np.nan
    median = {f: np.median([own[i] for i in rows if labels[i] == f]) for f in set(labels[rows])}
    return looks_like, [own[i] / median[labels[i]] for i in rows]


def svg(paths, labels, rows, flagged, D):
    """Each folder's tip paths in one panel: flagged red, the rest blue, starts green, and the most
    similar recording from any other folder dashed grey."""
    W, PAD, COLS = 260, 22, 5
    labels = np.asarray(labels)
    shown = sorted(set(labels[rows]))
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{COLS * W}" height="{-(-len(shown) // COLS) * W}" '
           'font-family="sans-serif" font-size="13"><rect width="100%" height="100%" fill="white"/>']
    for k, folder in enumerate(shown):
        ox, oy = k % COLS * W, k // COLS * W
        own = [i for i in rows if labels[i] == folder]
        others = np.flatnonzero(labels != folder)
        grey = [others[int(D[np.ix_(own, others)].min(0).argmin())]] if len(others) else []
        pts = np.vstack([paths[i] for i in own + grey])
        lo, hi = pts.min(0), pts.max(0)
        scale = (W - 2 * PAD - 20) / max((hi - lo).max(), 1e-9)

        def points(p):
            return " ".join(f"{ox + PAD + (x - lo[0]) * scale:.1f},{oy + PAD + 20 + (hi[1] - y) * scale:.1f}"
                            for x, y in p)

        out.append(f'<rect x="{ox + 2}" y="{oy + 2}" width="{W - 4}" height="{W - 4}" fill="none" stroke="#ddd"/>')
        out.append(f'<text x="{ox + 8}" y="{oy + 18}">{folder}'
                   + "".join(f' <tspan fill="#888">(grey: {labels[i]})</tspan>' for i in grey) + "</text>")
        for i in grey:
            out.append(f'<polyline points="{points(paths[i])}" fill="none" stroke="#888" stroke-width="2" '
                       'stroke-dasharray="5,4"/>')
        for i in sorted(own, key=lambda i: i in flagged):  # flagged ones last, so on top
            red = i in flagged
            out.append(f'<polyline points="{points(paths[i])}" fill="none" stroke="{"#d62728" if red else "#1f77b4"}" '
                       f'stroke-width="{2 if red else 1.2}" opacity="{1 if red else 0.45}"/>')
            x, y = points(paths[i][:1]).split(",")
            out.append(f'<circle cx="{x}" cy="{y}" r="3" fill="#2ca02c"/>')
    return "\n".join(out + ["</svg>"])


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--person", required=True, help="whose recordings, e.g. toa")
    ap.add_argument("--gestures", nargs="+", help="only these folders (default: all of the person's)")
    args = ap.parse_args()

    _, recordings = load()
    mine = [r for r in recordings if r.person == args.person and not r.gesture.startswith("_")]
    labels = [r.gesture for r in mine]
    missing = set(args.gestures or ()) - set(labels)
    if not mine or missing:
        ap.error(f"no recordings of {args.person}'s" + (f" in {sorted(missing)}" if missing else ""))
    rows = [i for i, g in enumerate(labels) if not args.gestures or g in args.gestures]

    print(f"comparing {len(rows)} recordings with all {len(mine)} of {args.person}'s...")
    paths = np.array([tip_path(r.samples) for r in mine])
    D = np.full((len(mine), len(mine)), np.nan)
    for i in rows:
        todo = [j for j in range(len(mine)) if j != i and np.isnan(D[i, j])]
        if todo:
            D[i, todo] = D[todo, i] = dtw_many(paths[i], paths[todo])
    looks_like, unlike = compare(D, labels, rows)

    flagged = {}
    for i, like, times in zip(rows, looks_like, unlike):
        r = mine[i]
        clipped = int((np.abs(r.samples[:, 3:].astype(int)) >= GYRO_LIMIT).any(1).sum())
        flags = [f"looks like {like}"] if like != r.gesture else []
        flags += [f"unlike the rest of its folder ({times:.1f}x)"] if times > UNLIKE else []
        flags += ["junk"] if is_junk(r.samples, MIN_TRAVELS[0], TWIST_SHARES[0]) else []
        flags += [f"{clipped} samples clipped"] if clipped > MAX_CLIPPED else []
        # wrong_way takes collect.py's rows, which end in the button column
        flags += ["went the wrong way round"] if wrong_way(r.gesture, np.c_[r.samples, np.ones(len(r.samples))]) else []
        if flags:
            flagged[i] = flags

    for folder in sorted(set(labels[i] for i in rows)):
        own = [i for i in rows if labels[i] == folder]
        secs = [len(mine[i].samples) / RATE_HZ for i in own]
        print(f"\n{folder}: {len(own)} recordings, {min(secs):.2f}-{max(secs):.2f} s")
        for i in own:
            if i in flagged:
                print(f"  {mine[i].path.name}  {len(mine[i].samples) / RATE_HZ:.2f} s  " + ", ".join(flagged[i]))
    print(f"\n{len(flagged)} of {len(rows)} flagged")

    out = Path(tempfile.gettempdir()) / f"recordings_{args.person}.svg"
    out.write_text(svg(paths, labels, rows, flagged, D))
    print(f"picture: {out}")
    webbrowser.open(out.as_uri())


if __name__ == "__main__":
    main()
