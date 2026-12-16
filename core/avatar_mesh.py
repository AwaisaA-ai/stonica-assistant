"""
A human head built from formulas, not an asset.

The cranium is a UV ellipsoid, the jaw is a tapered continuation of it, and the
neck is a short cylinder. Everything is generated at startup, so the avatar
costs no download and looks identical on every machine. The mesh is deliberately
low-poly: it is drawn as a holographic wireframe, and a dense mesh would read as
noise rather than a face.
"""

from __future__ import annotations

import math

import numpy as np


def _ellipsoid(rings: int = 18, segments: int = 28) -> tuple[np.ndarray, np.ndarray]:
    verts = []
    for i in range(rings + 1):
        v = i / rings
        phi = v * math.pi
        for j in range(segments):
            u = j / segments
            theta = u * 2.0 * math.pi
            x = math.sin(phi) * math.cos(theta)
            y = math.cos(phi)
            z = math.sin(phi) * math.sin(theta)
            # Head proportions: taller than wide, slightly deeper than wide.
            verts.append((x * 0.80, y * 1.00, z * 0.86))
    faces = []
    for i in range(rings):
        for j in range(segments):
            a = i * segments + j
            b = i * segments + (j + 1) % segments
            c = (i + 1) * segments + j
            d = (i + 1) * segments + (j + 1) % segments
            faces.append((a, c, b))
            faces.append((b, c, d))
    return np.asarray(verts, dtype=np.float64), np.asarray(faces, dtype=np.int32)


def _shape_jaw(verts: np.ndarray) -> np.ndarray:
    """Taper the lower half into a jaw and push the chin forward slightly."""
    out = verts.copy()
    for index, (x, y, z) in enumerate(out):
        if y < 0.0:
            t = min(1.0, -y)
            # Narrow towards the chin, and pull the very bottom forward in z.
            taper = 1.0 - 0.42 * (t ** 1.6)
            out[index, 0] = x * taper
            out[index, 2] = z * (1.0 - 0.22 * t) - 0.06 * (t ** 3)
            # Flatten the back of the skull a little.
            if z < 0:
                out[index, 2] *= 0.92
        else:
            # Slightly flatten the top so it reads as a skull, not a balloon.
            out[index, 1] = y * (1.0 - 0.06 * (y ** 2))
    return out


def _add_neck(verts: np.ndarray, faces: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    rings, segments = 6, 20
    start = len(verts)
    neck_verts = []
    for i in range(rings + 1):
        v = i / rings
        y = -0.92 - v * 0.55
        radius = 0.30 - 0.04 * v
        for j in range(segments):
            theta = j / segments * 2.0 * math.pi
            neck_verts.append(
                (math.cos(theta) * radius, y, math.sin(theta) * radius * 0.9)
            )
    neck_faces = []
    for i in range(rings):
        for j in range(segments):
            a = start + i * segments + j
            b = start + i * segments + (j + 1) % segments
            c = start + (i + 1) * segments + j
            d = start + (i + 1) * segments + (j + 1) % segments
            neck_faces.append((a, c, b))
            neck_faces.append((b, c, d))
    return (
        np.vstack([verts, np.asarray(neck_verts)]),
        np.vstack([faces, np.asarray(neck_faces, dtype=np.int32)]),
    )


def _vertex_normals(verts: np.ndarray, faces: np.ndarray) -> np.ndarray:
    normals = np.zeros_like(verts)
    for face in faces:
        a, b, c = verts[face[0]], verts[face[1]], verts[face[2]]
        n = np.cross(b - a, c - a)
        for index in face:
            normals[index] += n
    lengths = np.linalg.norm(normals, axis=1, keepdims=True)
    lengths[lengths == 0] = 1.0
    return normals / lengths


def _unique_edges(faces: np.ndarray) -> np.ndarray:
    edges = set()
    for a, b, c in faces:
        for pair in ((a, b), (b, c), (c, a)):
            edges.add(tuple(sorted(pair)))
    return np.asarray(sorted(edges), dtype=np.int32)


_MESH: dict | None = None


def build_head() -> dict:
    verts, faces = _ellipsoid()
    verts = _shape_jaw(verts)
    verts, faces = _add_neck(verts, faces)
    normals = _vertex_normals(verts, faces)
    edges = _unique_edges(faces)

    # Landmarks are picked from the generated surface, not from a scan: eyes at
    # ±0.27 on the equator, brows a little above, mouth on the lower jaw.
    def nearest(target):
        target = np.asarray(target, dtype=np.float64)
        distances = np.linalg.norm(verts - target, axis=1)
        return int(np.argmin(distances))

    landmarks = {
        "left_eye": nearest((-0.27, 0.12, 0.78)),
        "right_eye": nearest((0.27, 0.12, 0.78)),
        "nose": nearest((0.0, -0.05, 0.92)),
        "mouth": nearest((0.0, -0.38, 0.76)),
        "chin": nearest((0.0, -0.92, 0.40)),
        "brow_l": nearest((-0.27, 0.28, 0.75)),
        "brow_r": nearest((0.27, 0.28, 0.75)),
    }
    return {
        "verts": verts,
        "faces": faces,
        "normals": normals,
        "edges": edges,
        "landmarks": landmarks,
    }


def get_head_mesh() -> dict:
    global _MESH
    if _MESH is None:
        _MESH = build_head()
    return _MESH
