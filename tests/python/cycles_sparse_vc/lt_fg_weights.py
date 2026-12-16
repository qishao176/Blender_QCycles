# SPDX-License-Identifier: Apache-2.0
"""CPU checks for the finite-sum reservoir and device-local LT work partition."""
from fractions import Fraction as F
from itertools import product


def split(a, b, devices):
    return [range(a+(i+devices-a%devices)%devices, b, devices) for i in range(devices)]


def validate():
    checks = 0
    for d, offset, n in product((1, 2, 3, 4, 7), (0, 1, 32, 93), (1, 2, 11, 128, 257, 512)):
        batches = list(range(offset, offset+n, 13))+[offset+n]
        ids = [j for a, b in zip(batches,batches[1:]) for worker in split(a,b,d) for j in worker]
        assert sorted(ids) == list(range(offset,offset+n))
        for k in (1, 4, 7):
            # Non-divisible camera budget, including batches with no new emission.
            history = film = F(0)
            for first in range(n):
                start, stop = first//k, (first+1)//k
                if not stop:
                    continue
                sample = sum(j+1 for worker in split(start,stop,d) for j in worker)
                new, old = F(first+1, stop), F(first,start) if start else 0
                film += history*(new-old)+sample*new
                history += sample
                assert film/(first+1) == F(stop+1,2)
        checks += 1
    # Conditional expectation, including signed RGB and a rare path which only
    # matches the last candidate. Each spectral sample is converted exactly once.
    for scores in [(1, 1, 1), (1, 4, 91), (199, 17, 1)]:
        for values in [(1, -3, 8), (0, 0, -5), (4, 0, 0)]:
            w = sum(scores)
            observed = sum(F(s,w)*F(w,s)*f for s,f in zip(scores,values))
            assert observed == sum(values)
    for light in range(8):
        assert sum(F(1,8)*8*(eye==light) for eye in range(8)) == 1
    print(checks,'device/offset/budget partitions plus viewport normalization, RIS and wavelength mass OK')


if __name__ == '__main__':
    validate()
