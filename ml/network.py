"""The network that describes secret gestures (ADR 0004), how it is trained, and a Lock backend that uses it.

A description is a fixed-length list of numbers whose direction says what the gesture is. Needs
PyTorch; lock.py and its DTW backend don't.
"""
import numpy as np
import torch
from torch import nn
from torch.nn import functional as F

from lock import POINTS, tip_path

DESCRIPTION_LENGTH = 32  # numbers in a description
SEGMENTS = 4  # stretches along the path that are pooled apart, so the order of parts is kept
assert POINTS % (8 * SEGMENTS) == 0, "three halvings, then SEGMENTS equal stretches"
# shortcut: the cosine classifier's scale and margin are #10's starting values, and EPOCHS, the batch size
# and the learning rate are guesses; tune them on the held-out rounds once real long gestures are recorded
SCALE, MARGIN = 16, 0.3
EPOCHS = 30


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


def fit(paths, labels):
    """A fresh description network, trained as a cosine classifier with a margin (CosFace) on tip paths.

    paths are (n, POINTS, 2) as tip_path gives them, labels their classes numbered from 0. Each class
    gets a direction in a classifier head, and a path is scored by the cosine between its description
    and each direction, its own class's lowered by MARGIN. The head is thrown away afterwards: only the
    description part is returned.
    """
    torch.manual_seed(0)
    model = build()
    x, y = torch.from_numpy(np.asarray(paths, np.float32).transpose(0, 2, 1)), torch.as_tensor(labels)
    head = nn.Parameter(torch.randn(int(y.max()) + 1, DESCRIPTION_LENGTH))
    optimizer = torch.optim.Adam([*model.parameters(), head], 2e-3)
    for _ in range(EPOCHS):
        for i in torch.randperm(len(x)).split(64):
            cosine = F.normalize(model(x[i])) @ F.normalize(head).T
            optimizer.zero_grad()
            F.cross_entropy(SCALE * (cosine - MARGIN * F.one_hot(y[i], len(head))), y[i]).backward()
            optimizer.step()
    return model.eval()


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
