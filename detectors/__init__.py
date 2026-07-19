"""
Detection module for CS2 bot.

Currently ships a single YOLOv8/ultralytics detector (which also loads
compiled .engine/.onnx models - see YOLOv8Detector.is_compiled). main.py
instantiates YOLOv8Detector directly; there's no runtime type switch, so no
factory here.
"""

from .base import BaseDetector
from .yolov8 import YOLOv8Detector

__all__ = [
    "BaseDetector",
    "YOLOv8Detector",
]
