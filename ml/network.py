"""The network that describes secret gestures (ADR 0004), how it is trained, and a Lock backend that uses it.

A description is a fixed-length list of numbers whose direction says what the gesture is. Needs
PyTorch; lock.py and its DTW backend don't.
"""
import numpy as np
import torch
from torch import nn
from torch.nn import functional as F

from lock import POINTS, resample, tip_path

DESCRIPTION_LENGTH = 32  # numbers in a description
SEGMENTS = 4  # stretches along the path that are pooled apart, so the order of parts is kept
assert POINTS % (8 * SEGMENTS) == 0, "three halvings, then SEGMENTS equal stretches"
# Tuned on evaluate.py's rounds over 4 training seeds on 2026-12-02: false rejects averaged 14.6% at 30
# epochs, 10.2% at 60, 9.7% at 100 (8.2-10.4%) and 9.0% at 150 (7.5-11.2%); 100 varied least. A margin of
# 0.4 averaged 9.4% but one seed gave 14.6%.
# shortcut: the rounds that chose these also judge them, so the report is a little optimistic; check
# again on a new person's recordings
SCALE, MARGIN = 16, 0.3
EPOCHS = 100
# How far a simulated take may stray from its recording, while staying the same gesture. Half these
# (11.9%) and double (14.5%) both did worse at 60 epochs.
ROTATE = np.radians(15)  # the wand held turned a little
STRETCH = 0.2  # each way's size changes by up to this share (log scale), so proportions change
WOBBLE = 0.03  # a smooth drift along the path, in path sizes
TRIM = 6  # points cut from either end at most: pressed or released a little late or early


def build():
    """The description network: a tip path as (2, POINTS) right and up in, DESCRIPTION_LENGTH numbers out.

    Only convolution, ReLU, pooling and dense layers, which ST Edge AI converts for the STM32. Every
    path has POINTS points, so a position in the input is always the same fraction of the way along.
    The convolutions halve the length three times, then each of SEGMENTS stretches is max-pooled on
    its own; one maximum over the whole path would describe circle-then-Z and Z-then-circle alike.
    """
    return nn.Sequential(
        nn.Conv1d(2, 16, 7, stride=2, padding=3), nn.ReLU(),
        nn.Conv1d(16, 32, 5, stride=2, padding=2), nn.ReLU(),
        nn.Conv1d(32, 32, 3, stride=2, padding=1), nn.ReLU(),
        nn.MaxPool1d(POINTS // 8 // SEGMENTS), nn.Flatten(), nn.Linear(32 * SEGMENTS, DESCRIPTION_LENGTH),
    )


def simulate(paths, rng):
    """Another take of each tip path, as its performer might have drawn it: turned a little, stretched
    one way or the other, wobbling, and pressed or released a little late or early. For training only:
    enrolment tries and reads are always real recordings, so a simulated take can't make the lock
    look better than it is.
    """
    # All paths at once, as one at a time took 40% of training; resample() spelled out for many paths
    n, rows = len(paths), np.arange(len(paths))[:, None]
    a = rng.uniform(-ROTATE, ROTATE, n)
    turn = np.stack([np.c_[np.cos(a), np.sin(a)], np.c_[-np.sin(a), np.cos(a)]], 1)  # anticlockwise, for row vectors
    stretch = np.exp(rng.uniform(-STRETCH, STRETCH, (n, 1, 2)))
    # wobble: 3 sine waves along the path each way, sin(x + phase) = sin x cos phase + cos x sin phase
    k = np.arange(1, 4)
    amp, phase = rng.uniform(-WOBBLE, WOBBLE, (n, 3, 2)) / k[:, None], rng.uniform(0, 2 * np.pi, (n, 3, 2))
    x = np.pi * np.linspace(0, 1, POINTS)[:, None] * k
    tip = paths * stretch @ turn + np.sin(x) @ (amp * np.cos(phase)) + np.cos(x) @ (amp * np.sin(phase))
    start, end = rng.integers(0, TRIM + 1, (2, n, 1))
    last = POINTS - 1 - end  # the kept part is tip[start:last + 1]
    along = np.c_[np.zeros(n), np.cumsum(np.linalg.norm(np.diff(tip, axis=1), axis=2), 1)]
    lo, hi = np.take_along_axis(along, start, 1), np.take_along_axis(along, last, 1)
    at = lo + (hi - lo) * np.linspace(0, 1, POINTS)
    # each point's segment: the last kept point at or before it, found for all rows in one search by
    # lifting each row above the one before
    lift = rows * (along[:, -1].max() + 1)
    i = np.searchsorted((along + lift).ravel(), (at + lift).ravel(), "right").reshape(n, POINTS) - rows * POINTS - 1
    i = np.clip(i, start, last - 1)
    gap = np.take_along_axis(along, i + 1, 1) - np.take_along_axis(along, i, 1)
    frac = np.divide(at - np.take_along_axis(along, i, 1), gap, out=np.zeros_like(at), where=gap > 0)[..., None]
    out = tip[rows, i] + frac * (tip[rows, i + 1] - tip[rows, i])
    out -= out[:, :1]
    extent = np.ptp(out, 1).max(1)[:, None, None]
    return (out / np.where(extent > 0, extent, 1)).astype(paths.dtype)


def fit(paths, labels):
    """A fresh description network, trained as a cosine classifier with a margin (CosFace) on tip paths.

    paths are (n, POINTS, 2) as tip_path gives them, labels their classes numbered from 0. Each class
    gets a direction in a classifier head, and a path is scored by the cosine between its description
    and each direction, its own class's lowered by MARGIN. Every epoch trains on a fresh simulated take
    of each path, since a few recordings per gesture can't show all the ways its performer draws it.
    The head is thrown away afterwards: only the description part is returned.
    """
    torch.manual_seed(0)
    rng = np.random.default_rng(torch.initial_seed())  # one seed for the weights and the simulated takes
    device = "cuda" if torch.cuda.is_available() else "cpu"  # the same training either way, only faster
    model = build().to(device)
    paths, y = np.asarray(paths, np.float32), torch.as_tensor(labels, device=device)
    head = nn.Parameter(torch.randn(int(y.max()) + 1, DESCRIPTION_LENGTH).to(device))
    optimizer = torch.optim.Adam([*model.parameters(), head], 2e-3)
    for _ in range(EPOCHS):
        x = torch.from_numpy(simulate(paths, rng).transpose(0, 2, 1)).to(device)
        for i in torch.randperm(len(x)).to(device).split(64):
            cosine = F.normalize(model(x[i])) @ F.normalize(head).T
            optimizer.zero_grad()
            F.cross_entropy(SCALE * (cosine - MARGIN * F.one_hot(y[i], len(head))), y[i]).backward()
            optimizer.step()
    return model.cpu().eval()  # described and exported on the CPU, as the STM32 runs it


def unit(v):
    norm = np.linalg.norm(v)
    return v / norm if norm else v


class Network:
    """A backend for Lock comparing descriptions. It keeps recordings as their unit-length
    descriptions averaged and scaled to unit length again, and two of those are 1 - their cosine
    similarity apart.
    """

    def __init__(self, model):
        self.model = model.eval()

    def prepare(self, samples):
        x = torch.from_numpy(tip_path(samples).T.astype(np.float32))[None]
        with torch.no_grad():
            return unit(self.model(x)[0].numpy().astype(float))

    def combine(self, prepared):
        return unit(np.mean(prepared, 0))

    def distance(self, a, b):
        return 1 - a @ b
