# SPDX-License-Identifier: GPL-3.0-or-later
"""SDK v1 adapter. The process exits on any invalid mapping or unrecognized wire header."""
import ctypes as ct
import struct
import sys
from pathlib import Path

sys.path[:0] = [str(Path(__file__).parent), sys.argv[1]]
api = ct.WinDLL('kernel32', use_last_error=True)
ptr = ct.c_void_p
u32 = ct.c_uint32
for name, args, result in [
    ('MapViewOfFile', [ptr, u32, u32, u32, ct.c_size_t], ptr),
    ('UnmapViewOfFile', [ptr], ct.c_int), ('CloseHandle', [ptr], ct.c_int),
    ('SetEvent', [ptr], ct.c_int), ('WaitForSingleObject', [ptr, u32], u32)]:
    f = getattr(api, name)
    f.argtypes, f.restype = args, result


def mapping(handle, length, read):
    p = api.MapViewOfFile(handle, 4 if read else 2, 0, 0, length)
    if not p:
        raise ct.WinError(ct.get_last_error())
    return p


def read(handle, length):
    p = mapping(handle, length, True)
    try:
        return ct.string_at(p, length)
    finally:
        api.UnmapViewOfFile(p)


def write(handle, data):
    p = mapping(handle, len(data), False)
    ct.memmove(p, data, len(data))
    api.UnmapViewOfFile(p)


def compute(handle, count):
    import numpy as np
    from solve import solve
    if count != 15:
        raise ValueError('unexpected socket layout')
    table = read(handle, 72 * count)
    planes = list(struct.iter_unpack('<40sIIIIQQ', table))
    end = len(table)
    expected = (5,14,15,16,17,3,3,5,14,15,16,17,1,1,11)
    for rec, kind in zip(planes, expected):
        name, typ, domain, access, stride, offset, num = rec
        if typ != kind or num > 49152 or (num and offset != end) or stride > 40:
            raise ValueError('invalid tetrahedron data')
        end += stride * num
    data = read(handle, end)

    def column(i):
        _, _, _, _, stride, offset, num = planes[i]
        return data[offset:offset + num * stride]

    def vector(i):
        return np.frombuffer(column(i), '<f4').reshape(-1, 3).astype(np.float64)

    # Each consecutive group of four points must describe one closed tetrahedron.
    for start in (0, 7):
        n = planes[start][-1]
        if n % 4 or n > 4096 or (not start and not n):
            raise ValueError('Need groups of four tetrahedron vertices')
        offsets = np.frombuffer(column(start+2), '<i4')
        faces = np.frombuffer(column(start+3), '<i4').reshape(-1, 3)
        if len(faces) != n or not np.all(np.diff(offsets) == 3):
            raise ValueError('Expected triangulated tetrahedra')
        keys = {tuple(sorted(f)) for f in faces}
        from itertools import combinations
        if any(face not in keys for j in range(0, n, 4) for face in combinations(range(j, j+4), 3)):
            raise ValueError('Tetrahedron triangles must use consecutive groups of four')
    dt, young = (struct.unpack('<f', column(i))[0] for i in (12,13))
    pos, rest, vel, obstacle = (vector(i) for i in (0,5,6,7))
    if dt:
        pos, vel = solve(rest, pos, vel, obstacle, dt, young)
    shape = struct.pack('<6I', 12, len(pos), planes[1][-1], planes[2][-1]-1, planes[3][-1], 0)
    payload = pos.astype('<f4').tobytes() + b''.join(column(k) for k in range(1, 6))
    return shape, payload + vel.astype('<f4').tobytes()


task, reply, ready, done = map(int, sys.argv[2:])
source = mapping(task, 65808, True)
target = mapping(reply, 400, False)
generation = pending = None
while api.WaitForSingleObject(ready, 0xffffffff) == 0:
    t = ct.string_at(source, 272)
    magic, version, op, _, gen, req, src, dst, size, col = struct.unpack_from('<4I5QI', t)
    if (magic != 0x31584e51 or version != 1 or not gen or
            t[80:144].rstrip(b'\0') != b'qx_ipc@0.1.0'):
        sys.exit(2)
    r = bytearray(400)
    r[:32], r[80:144] = t[:32], t[80:144]
    try:
        if op == 1 and not generation:
            generation = gen
        elif gen != generation or t[144:208].rstrip(b'\0') != b'step':
            sys.exit(3)
        elif op == 10 and pending is None:
            shape, payload = compute(src, col)
            pending = req
            write(dst, shape)
            struct.pack_into('<QQIII', r, 40, 24, 1, 24, 12, 2)
        elif op == 11 and req == pending and size == len(payload):
            write(dst, payload)
            pending = payload = None
            struct.pack_into('<QQIII', r, 40, size, size//4, 4, 6, 2)
        else:
            sys.exit(4)
    except Exception as e:
        diagnostic = (type(e).__name__ + ' ' + str(e)).encode('ascii', 'replace')[:220]
        r[144:144+len(diagnostic)] = bytes(c if 32 <= c <= 126 else 32 for c in diagnostic)
        struct.pack_into('<I', r, 68, 5)
    finally:
        if src:
            api.CloseHandle(src)
        if dst:
            api.CloseHandle(dst)
    ct.memmove(target, bytes(r), 400)
    if not api.SetEvent(done):
        break
