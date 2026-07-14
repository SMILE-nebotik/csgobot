"""
Wayland-compatible screen grabber using grim.
For use with Wayland compositors like Hyprland, Sway, etc.
"""
import subprocess
import numpy as np
import cv2
from typing import Optional, Dict, Any
from .base import BaseGrabber


class WaylandGrimGrabber(BaseGrabber):
    """
    Screen grabber for Wayland using grim.
    Captures screenshots via grim and converts to numpy arrays.
    """

    _type = "wayland_grim"

    def __init__(self, **kwargs):
        """Initialize Wayland grim grabber."""
        super().__init__()
        self._check_grim_available()

    def _check_grim_available(self):
        """Check if grim is installed."""
        try:
            subprocess.run(
                ["grim", "-h"],
                capture_output=True,
                check=True
            )
        except (FileNotFoundError, subprocess.CalledProcessError):
            raise RuntimeError(
                "grim is not installed. Install it: sudo pacman -S grim"
            )

    def get_image(self, region: Optional[Dict[str, Any]] = None) -> Optional[np.ndarray]:
        """
        Capture screen region using grim.

        Args:
            region: Dictionary with keys: left, top, width, height

        Returns:
            numpy array in BGR format (OpenCV), or None on error
        """
        try:
            # Build grim command
            cmd = ["grim", "-t", "ppm", "-"]  # Output PPM to stdout

            if region:
                # Geometry format: "X,Y WIDTHxHEIGHT"
                left = region.get("left", 0)
                top = region.get("top", 0)
                width = region.get("width", 1920)
                height = region.get("height", 1080)
                geometry = f"{left},{top} {width}x{height}"
                cmd.extend(["-g", geometry])

            # Execute grim
            result = subprocess.run(
                cmd,
                capture_output=True,
                check=True
            )

            # Parse PPM format (simple format: P6\nwidth height\n255\nRGB data)
            ppm_data = result.stdout

            # Find the header end (after "255\n")
            header_end = ppm_data.find(b'255\n') + 4
            if header_end < 4:
                return None

            # Parse header to get dimensions
            header = ppm_data[:header_end].decode('ascii')
            lines = header.strip().split('\n')

            # Skip P6 line
            dims_line = lines[1]
            width, height = map(int, dims_line.split())

            # Extract raw RGB data
            raw_data = ppm_data[header_end:]

            # Convert to numpy array (RGB)
            img = np.frombuffer(raw_data, dtype=np.uint8)
            img = img.reshape((height, width, 3))

            # Convert RGB to BGR (OpenCV format)
            img = cv2.cvtColor(img, cv2.COLOR_RGB2BGR)

            return img

        except subprocess.CalledProcessError as e:
            return None
        except Exception as e:
            return None

    def cleanup(self) -> None:
        """No cleanup needed for grim."""
        pass
