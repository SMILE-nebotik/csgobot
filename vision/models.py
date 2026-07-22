"""Find the detector weights on disk and work out which one is best.

Drop a new model into vision/yolov8/ and it shows up by itself - nothing to
register. Each file is asked what it is, rather than guessed at from its
name:

  .pt      torch checkpoint - carries both the class names and the training
           metrics (mAP), so this is where quality numbers come from
  .onnx    ultralytics writes the class names into the ONNX metadata
  .engine  ultralytics prefixes the TensorRT blob with a JSON header

Only models whose classes match what the bot expects are offered. That check
matters: a stock yolov8n.pt sitting in the same folder is trained on COCO's
80 classes, so picking it would have the bot aiming at "person" boxes where
it expects head boxes.

Exported files inherit the metrics of the .pt they came from (same stem), so
a .engine still gets ranked by real numbers.

torch is imported ONLY when the cache is stale - importing it costs over a
second, and config.py runs in every worker process.
"""
import json
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Sequence

# Fastest first: TensorRT beats ONNX beats a raw torch checkpoint. Used to
# break ties between exports of the SAME model.
_FORMAT_RANK = {".engine": 0, ".onnx": 1, ".pt": 2}
CACHE_NAME = ".model_index.json"


@dataclass
class ModelInfo:
    path: str                       # "./vision/yolov8/x.engine", as config wants it
    fmt: str                        # ".engine" / ".onnx" / ".pt"
    class_names: List[str]
    map50: Optional[float]
    map5095: Optional[float]
    size_mb: float
    mtime: float = 0.0

    @property
    def fitness(self) -> float:
        """Ultralytics' own quality score. Unknown metrics rank last."""
        if self.map5095 is None and self.map50 is None:
            return -1.0
        return 0.1 * (self.map50 or 0.0) + 0.9 * (self.map5095 or 0.0)

    @property
    def label(self) -> str:
        """Both mAP numbers are shown: ranking uses mAP50-95 (the strict one)
        far more than mAP50, so showing only mAP50 makes the order look wrong.
        """
        name = Path(self.path).name
        kind = {".engine": "TensorRT", ".onnx": "ONNX", ".pt": "PyTorch"}[self.fmt]
        if self.map50 is None and self.map5095 is None:
            acc = "метрики невідомі"
        else:
            acc = (f"mAP50 {(self.map50 or 0) * 100:.1f}% / "
                   f"mAP50-95 {(self.map5095 or 0) * 100:.1f}%")
        return f"{name}  —  {acc} · {kind} · {self.size_mb:.0f}MB"


def _stem(path: Path) -> str:
    """cs2_x.fp16.onnx -> cs2_x, so an export is tied to its source .pt."""
    return re.sub(r"\.fp16$", "", path.stem)


def _names_from_map(raw) -> Optional[List[str]]:
    """Ultralytics stores names as {0: 'c', 1: 'ch', ...} (keys may be str).

    In ONNX metadata that arrives as a Python repr - unquoted integer keys,
    single-quoted values - which is not JSON, so it gets parsed as a literal.
    """
    if isinstance(raw, str):
        try:
            import ast
            raw = ast.literal_eval(raw)
        except Exception:
            try:
                raw = json.loads(raw)
            except Exception:
                return None
    if isinstance(raw, dict):
        try:
            return [raw[k] for k in sorted(raw, key=lambda v: int(v))]
        except Exception:
            return None
    if isinstance(raw, (list, tuple)):
        return list(raw)
    return None


def _read_engine(path: Path) -> dict:
    """TensorRT export: 4-byte little-endian length, then a JSON header."""
    try:
        with open(path, "rb") as fh:
            n = int.from_bytes(fh.read(4), "little")
            if not (0 < n < 1 << 20):
                return {}
            meta = json.loads(fh.read(n).decode("utf-8"))
        return {"class_names": _names_from_map(meta.get("names"))}
    except Exception:
        return {}


def _read_onnx(path: Path) -> dict:
    try:
        import onnx
        model = onnx.load(str(path), load_external_data=False)
        props = {p.key: p.value for p in model.metadata_props}
        return {"class_names": _names_from_map(props.get("names"))}
    except Exception:
        return {}


def _read_pt(path: Path) -> dict:
    try:
        import torch
        ck = torch.load(path, map_location="cpu", weights_only=False)
        if not isinstance(ck, dict):
            return {}
        names = getattr(ck.get("model"), "names", None)
        m = ck.get("train_metrics") or {}
        return {
            "class_names": _names_from_map(names),
            "map50": m.get("metrics/mAP50(B)"),
            "map5095": m.get("metrics/mAP50-95(B)"),
        }
    except Exception:
        return {}


def _probe(path: Path) -> dict:
    return {".engine": _read_engine, ".onnx": _read_onnx,
            ".pt": _read_pt}.get(path.suffix, lambda _p: {})(path)


def _scan(models_dir: Path) -> List[Path]:
    out: List[Path] = []
    for ext in _FORMAT_RANK:
        out += sorted(models_dir.glob(f"*{ext}"))
    return out


def index(models_dir, refresh: bool = False) -> Dict[str, dict]:
    """Metadata for every model file, cached on disk.

    The cache is keyed by size+mtime, so editing or adding a file invalidates
    just that entry and everything else stays cheap to read.
    """
    models_dir = Path(models_dir)
    cache_path = models_dir / CACHE_NAME
    cache: Dict[str, dict] = {}
    if not refresh and cache_path.exists():
        try:
            cache = json.loads(cache_path.read_text(encoding="utf-8"))
        except Exception:
            cache = {}

    out: Dict[str, dict] = {}
    dirty = False
    for p in _scan(models_dir):
        try:
            st = p.stat()
        except OSError:
            continue
        key = p.name
        stamp = [st.st_size, int(st.st_mtime)]
        hit = cache.get(key)
        if hit and hit.get("stamp") == stamp:
            out[key] = hit
            continue
        entry = {"stamp": stamp, **_probe(p)}
        out[key] = entry
        dirty = True

    if dirty or len(out) != len(cache):
        try:
            cache_path.write_text(json.dumps(out), encoding="utf-8")
        except OSError:
            pass                       # read-only dir: just don't cache
    return out


def discover(models_dir, want_classes: Sequence[str],
             root: Optional[Path] = None) -> List[ModelInfo]:
    """Compatible models, best first.

    Ranked by training quality; ties (the same model exported to several
    formats) go to the fastest format. Metrics come from the matching .pt
    when the file itself carries none.
    """
    models_dir = Path(models_dir)
    root = Path(root) if root else models_dir.resolve().parent.parent
    meta = index(models_dir)
    want = list(want_classes)

    by_stem: Dict[str, dict] = {}
    for name, e in meta.items():
        if e.get("map50") is not None or e.get("map5095") is not None:
            by_stem[_stem(Path(name))] = e

    found: List[ModelInfo] = []
    for name, e in meta.items():
        p = models_dir / name
        if e.get("class_names") != want:
            continue                   # wrong classes (or unreadable) - unusable
        src = by_stem.get(_stem(p), {})
        try:
            size_mb = p.stat().st_size / 1e6
        except OSError:
            continue
        try:
            rel = "./" + os.path.relpath(p, root)
        except ValueError:
            rel = str(p)
        found.append(ModelInfo(
            path=rel, fmt=p.suffix, class_names=list(want),
            map50=e.get("map50", src.get("map50")) or src.get("map50"),
            map5095=e.get("map5095", src.get("map5095")) or src.get("map5095"),
            size_mb=size_mb,
            mtime=p.stat().st_mtime,
        ))

    # Newest first among models with no metrics at all (a .engine dropped in
    # without its .pt) - otherwise they'd order arbitrarily by filename.
    found.sort(key=lambda m: (-m.fitness, _FORMAT_RANK.get(m.fmt, 9), -m.mtime, m.path))
    return found


def pick_best(models_dir, want_classes, root: Optional[Path] = None,
              prefer_realtime: bool = True) -> Optional[str]:
    """Path of the model to run by default, or None if nothing is usable.

    Accuracy alone picks the wrong file. Measured on an RTX 4070 at 640px:

        cs2_yolo11s_640.engine   mAP50-95 61.9%    2.3 ms
        cs2_yolo26n_640.engine   mAP50-95 61.5%    3.9 ms
        cs2_yolo11s_640.pt       mAP50-95 61.9%    9.4 ms
        cs2_yolov8m_v4.pt        mAP50-95 65.6%   23.5 ms
        cs2_yolov8m_v4.onnx      mAP50-95 65.6%   would not run on GPU here

    The most accurate model is ten times slower - it would eat the whole
    frame budget and the bot would aim at stale detections, which costs far
    more than the extra 4 points of mAP gain. So the default is the best
    model among TensorRT exports, the only format that is reliably fast.
    Everything else still shows up in the list to pick by hand.
    """
    models = discover(models_dir, want_classes, root)
    if not models:
        return None
    if prefer_realtime:
        engines = [m for m in models if m.fmt == ".engine"]
        if engines:
            return engines[0].path
    return models[0].path
