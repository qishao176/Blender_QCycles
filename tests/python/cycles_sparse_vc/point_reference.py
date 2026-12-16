# SPDX-License-Identifier: Apache-2.0
"""Independent high-sample pixel integrals for a point lamp over a Lambertian plate."""

import argparse
from pathlib import Path
import sys

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from point_probe import SIZE, WIDTH, MIRROR_Z, PLATE, REFLECTANCE, LAMP_Z, POWER, X, Y


def integral(z, rect, reflectance, n=128):
    # Perspective pinhole, perpendicular plane. A BOX pixel maps to a square.
    # For a delta mirror the virtual emitter and projected rectangle give
    # exact support. Clip each pixel before sampling the smooth interior.
    step = WIDTH/SIZE
    a = np.linspace(-WIDTH/2, WIDTH/2, SIZE+1)
    x0, x1, y0, y1 = rect
    x, y = np.clip(a, x0, x1), np.clip(a, y0, y1)
    u = ((np.arange(n)+.5)/n)[None, :]
    xs = (x[:-1, None] + np.diff(x)[:, None]*u).ravel()**2
    result = np.zeros((SIZE, SIZE))
    for i in range(SIZE):
        if y[i] == y[i+1]:
            continue
        ys = (y[i] + (y[i+1]-y[i])*u.ravel())**2
        d2 = xs[None, :] + ys[:, None] + z*z
        values = z/(d2*np.sqrt(d2))
        result[i] = values.reshape(n, SIZE, n).mean((0, 2)) * (y[i+1]-y[i])*np.diff(x)
    # Independent closed-form solid angle at the four corners.
    a, b = np.meshgrid(x, y)
    solid = np.arctan2(a*b, z*np.sqrt(a*a + b*b + z*z))
    exact = np.diff(np.diff(solid, axis=0), axis=1)
    np.testing.assert_allclose(result, exact, rtol=2e-8, atol=1e-15)
    scale = np.array(PLATE)*POWER*reflectance/(4*np.pi**2*step**2)
    return result[::-1, :, None]*scale


def make_reference(root):
    direct = integral(LAMP_Z, (-WIDTH, WIDTH, -WIDTH, WIDTH), 1.)
    virtual = 2*MIRROR_Z-LAMP_Z
    scale = virtual/(MIRROR_Z-LAMP_Z)
    main, rare = [integral(virtual, np.array([lo, hi, *Y])*scale, REFLECTANCE)
                  for lo, hi in zip(X, X[1:])]
    combined = direct+main+rare
    print('REFERENCE', direct.mean(), combined.mean(), main.mean(), rare.mean(), flush=True)
    np.savez(root / 'plate_ref.npz', Combined=direct, Direct=direct)
    np.savez(root / 'mirror_ref.npz', Combined=combined, Direct=direct, Main=main, Rare=rare)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args(sys.argv[sys.argv.index('--')+1:])
    args.output.mkdir(parents=True, exist_ok=True)
    make_reference(args.output)
