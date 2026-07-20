"""
MapDetector - recognise which CS2 map we're on from the radar image.

Two sources (config MovementConfig.auto_map_source):

* "navmesh" (default, ZERO setup): compare the live radar to the SILHOUETTE of
  each map's walkable navmesh (movement/navdata/<map>_navmesh.json - the same
  meshes the navigator walks, already in radar-local 0..1 coords, so they line
  up with the radar box). We binarize the radar (Otsu: the drawn map is bright,
  the surround dark) and correlate that footprint against every map's rasterized
  navmesh footprint. This is what the user expected: "визначати карту по
  мінікарті по тих навмешах".

* "learned": match against thumbnails the user captures live with the "learn
  map" hotkey (ctrl+p), saved as movement/navdata/radar_sigs/<map>.png. More
  robust if the navmesh calibration for a map is off, but needs a one-time
  capture per map.

Matching in both cases is zero-mean normalized cross-correlation (brightness-
invariant): resize to a common size, subtract the mean, L2-normalize, dot.
Best score wins; below `min_score` we report "unknown" (which is what triggers
the auto-launch).
"""

import glob
import json
import os
from typing import Dict, Optional, Tuple

import cv2
import numpy as np


def _to_gray(img: np.ndarray) -> np.ndarray:
    if img.ndim == 3 and img.shape[2] == 4:
        return cv2.cvtColor(img, cv2.COLOR_BGRA2GRAY)
    if img.ndim == 3:
        return cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    return img


def _norm(f: np.ndarray) -> np.ndarray:
    f = f.astype(np.float32)
    f -= f.mean()
    n = float(np.linalg.norm(f))
    if n > 1e-6:
        f /= n
    return f


def _map_key(nav_filename: str) -> str:
    """de_dust2_navmesh.json -> dust2 (strip de_/cs_/ar_ prefix + _navmesh)."""
    base = os.path.basename(nav_filename)
    base = base.replace("_navmesh.json", "")
    for pre in ("de_", "cs_", "ar_"):
        if base.startswith(pre):
            base = base[len(pre):]
            break
    return base


class MapDetector:
    def __init__(self, sig_dir: str, navdata_dir: Optional[str] = None,
                 source: str = "navmesh", sig_size: int = 96,
                 min_score: float = 0.35):
        self.sig_dir = sig_dir
        self.navdata_dir = navdata_dir
        self.source = source
        self.sig_size = sig_size
        self.min_score = min_score
        self._sigs: Dict[str, np.ndarray] = {}
        self.reload()

    def reload(self) -> None:
        """(Re)load signatures for the active source."""
        self._sigs = {}
        if self.source == "navmesh" and self.navdata_dir:
            self._load_navmesh_silhouettes()
        else:
            self._load_learned()

    # ---- source: navmesh silhouettes ----
    def _load_navmesh_silhouettes(self) -> None:
        for p in sorted(glob.glob(os.path.join(self.navdata_dir, "*_navmesh.json"))):
            try:
                data = json.loads(open(p, encoding="utf-8").read())
                areas = data.get("areas", [])
            except Exception:
                continue
            if not areas:
                continue
            self._sigs[_map_key(p)] = self._silhouette_from_areas(areas)

    def _silhouette_from_areas(self, areas) -> np.ndarray:
        s = self.sig_size
        mask = np.zeros((s, s), np.float32)
        r = max(1, int(s * 0.02))
        for a in areas:
            x, y = float(a[0]), float(a[1])
            if 0.0 <= x <= 1.0 and 0.0 <= y <= 1.0:
                cv2.circle(mask, (int(x * (s - 1)), int(y * (s - 1))), r, 1.0, -1)
        mask = cv2.GaussianBlur(mask, (0, 0), s * 0.03)
        return _norm(mask)

    def _radar_footprint(self, radar_img: np.ndarray) -> np.ndarray:
        """Binarize the radar into a 'drawn map vs dark surround' footprint,
        matched to how the navmesh silhouette is built."""
        s = self.sig_size
        g = cv2.resize(_to_gray(radar_img), (s, s))
        _, b = cv2.threshold(g, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
        b = cv2.GaussianBlur(b.astype(np.float32) / 255.0, (0, 0), s * 0.03)
        return _norm(b)

    # ---- source: learned thumbnails ----
    def _load_learned(self) -> None:
        if not os.path.isdir(self.sig_dir):
            return
        for p in sorted(glob.glob(os.path.join(self.sig_dir, "*.png"))):
            img = cv2.imread(p, cv2.IMREAD_GRAYSCALE)
            if img is not None:
                self._sigs[os.path.splitext(os.path.basename(p))[0]] = self._prep_gray(img)

    def _prep_gray(self, gray: np.ndarray) -> np.ndarray:
        return _norm(cv2.resize(gray, (self.sig_size, self.sig_size)).astype(np.float32))

    def make_signature(self, radar_img: np.ndarray) -> np.ndarray:
        """Grayscale thumbnail to persist as a learned signature."""
        return cv2.resize(_to_gray(radar_img), (self.sig_size, self.sig_size))

    def save_signature(self, map_name: str, radar_img: np.ndarray) -> str:
        """Persist the current radar crop as the learned signature for
        `map_name` and hot-load it (also makes it usable in learned mode)."""
        os.makedirs(self.sig_dir, exist_ok=True)
        path = os.path.join(self.sig_dir, f"{map_name}.png")
        thumb = self.make_signature(radar_img)
        cv2.imwrite(path, thumb)
        if self.source != "navmesh":
            self._sigs[map_name] = self._prep_gray(thumb)
        return path

    # ---- common ----
    @property
    def has_signatures(self) -> bool:
        return bool(self._sigs)

    def _query(self, radar_img: np.ndarray) -> np.ndarray:
        if self.source == "navmesh":
            return self._radar_footprint(radar_img)
        return self._prep_gray(_to_gray(radar_img))

    def detect(self, radar_img: Optional[np.ndarray]) -> Tuple[Optional[str], float]:
        """Best-matching map name + score, or (None, score) if below threshold
        / no signatures / no image."""
        if not self._sigs or radar_img is None or radar_img.size == 0:
            return (None, 0.0)
        q = self._query(radar_img)
        best_name, best = None, -1.0
        for name, sig in self._sigs.items():
            score = float((q * sig).sum())
            if score > best:
                best, best_name = score, name
        if best < self.min_score:
            return (None, best)
        return (best_name, best)
