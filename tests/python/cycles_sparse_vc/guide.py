# SPDX-License-Identifier: Apache-2.0
"""Fit one frozen isotropic guide to a separate 1 spp VC pilot."""

import numpy as np


def fit_guide(offsets, weights):
    # One path per pixel, so each nonzero weight refers to exactly one hit.
    weights = np.asarray(weights, dtype=np.float64)
    offsets = np.asarray(offsets, dtype=np.float64)
    assert offsets.shape == weights.shape + (3,)
    valid = (weights > 0) & np.isfinite(weights) & np.isfinite(offsets).all(axis=-1)
    z = offsets[valid]
    w = weights[valid]
    result = dict(visible=len(w), effective_samples=0.0, rgba=[.5, .5, .5, 0.0])
    if not len(w):
        return result
    w /= w.max()
    w /= w.sum()
    result['effective_samples'] = float(1 / (w @ w))
    if result['effective_samples'] < 16 or not np.any(np.ptp(z, axis=0) > 0):
        return result
    mean = w @ z
    variance = float(w @ np.sum((z - mean)**2, axis=1) / 3)
    distance = float(np.linalg.norm(mean))
    if not (variance > 0 and distance > 0 and np.isfinite(variance + distance)):
        return result
    sigma = max(np.sqrt(variance), distance / 30)
    delta = mean / sigma
    result.update(mean=mean.tolist(), sigma=float(sigma), delta=delta.tolist(),
                  rgba=[*(.5 + delta / 64).tolist(), .5])
    return result
