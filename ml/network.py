"""The network that describes secret gestures (ADR 0004), and a Lock backend that uses it.

A description is a fixed-length list of numbers whose direction says what the gesture is. Needs
PyTorch; lock.py and its DTW backend don't.
"""
import numpy as np
import torch
from torch import nn

from lock import POINTS, tip_path

DESCRIPTION_LENGTH = 32  # numbers in a description
SEGMENTS = 4  # stretches along the path that are pooled apart, so the order of parts is kept
assert POINTS % (8 * SEGMENTS) == 0, "three halvings, then SEGMENTS equal stretches"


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
