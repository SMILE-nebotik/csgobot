"""
Recoil Compensation System (experimental, probably not works for now)

Compensates for weapon spray patterns by applying counter-movement
based on timing since first shot.

Spray patterns are loaded from CSV files with format:
    x_offset, y_offset, duration_ms
"""

import csv
import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Tuple, Optional

# Per-weapon compensation multipliers, written by tools/calibrate_recoil.py.
# Lives next to the pattern CSVs so a calibrated multiplier travels with the
# patterns it was measured against.
MULTIPLIERS_FILENAME = "multipliers.json"


@dataclass
class RecoilPattern:
    """A single step in a recoil pattern."""
    x: float  # Horizontal offset
    y: float  # Vertical offset
    duration_ms: float  # Duration of this step in milliseconds


@dataclass
class RecoilCompensator:
    """
    Compensates for weapon recoil by tracking shot timing
    and applying counter-movement from a spray pattern.
    """

    # Pattern data
    pattern: List[RecoilPattern] = field(default_factory=list)

    # Compensation multiplier (adjust based on sensitivity)
    multiplier: float = 1.0

    # State
    _firing: bool = False
    _shot_start_time: float = 0.0
    
    # Keep track of how much compensation we've already applied
    _applied_x: float = 0.0
    _applied_y: float = 0.0

    @classmethod
    def from_csv(cls, csv_path: str, multiplier: float = 1.0) -> "RecoilCompensator":
        """Load a recoil pattern from a CSV file."""
        pattern = []
        with open(csv_path, 'r', encoding='utf-8-sig') as f:
            reader = csv.reader(f)
            for row in reader:
                if len(row) >= 3:
                    pattern.append(RecoilPattern(
                        x=float(row[0]),
                        y=float(row[1]),
                        duration_ms=float(row[2]),
                    ))

        compensator = cls(multiplier=multiplier)
        compensator.pattern = pattern
        return compensator

    def start_firing(self) -> None:
        """Call when the player starts firing."""
        self._firing = True
        self._shot_start_time = time.time()
        self._applied_x = 0.0
        self._applied_y = 0.0

    def stop_firing(self) -> None:
        """Call when the player stops firing."""
        self._firing = False

    def is_firing(self) -> bool:
        """Check if currently tracking a spray."""
        return self._firing

    def _get_target_compensation_at_time(self, elapsed_ms: float) -> Tuple[float, float]:
        """Calculate the exact mathematical compensation needed at a specific time (Lerp)."""
        target_x = 0.0
        target_y = 0.0
        cumulative_time = 0.0

        for step in self.pattern:
            if elapsed_ms >= cumulative_time + step.duration_ms:
                # Full step completed
                target_x += step.x
                target_y += step.y
                cumulative_time += step.duration_ms
            else:
                # Partial step (Linear Interpolation)
                if step.duration_ms > 0:
                    fraction = (elapsed_ms - cumulative_time) / step.duration_ms
                    target_x += step.x * fraction
                    target_y += step.y * fraction
                break
                
        return target_x, target_y

    def get_compensation(self) -> Tuple[float, float]:
        """
        Get the recoil compensation offset for the CURRENT FRAME.
        Returns the delta since the last frame.
        """
        if not self._firing or not self.pattern:
            return (0.0, 0.0)

        elapsed_ms = (time.time() - self._shot_start_time) * 1000
        
        # Calculate exactly where the crosshair SHOULD be pulled to by now
        target_x, target_y = self._get_target_compensation_at_time(elapsed_ms)
        
        # The delta is the difference between where we need to be and where we already moved
        delta_x = target_x - self._applied_x
        delta_y = target_y - self._applied_y
        
        # Update state
        self._applied_x = target_x
        self._applied_y = target_y

        # Apply multiplier and return
        # Note: Y is typically inverted (positive = down in screen coords to pull down)
        return (
            delta_x * self.multiplier,
            -delta_y * self.multiplier, 
        )

    def get_cumulative_compensation(self) -> Tuple[float, float]:
        """Get total cumulative recoil compensation (sum of all steps so far)."""
        if not self._firing or not self.pattern:
            return (0.0, 0.0)

        elapsed_ms = (time.time() - self._shot_start_time) * 1000
        target_x, target_y = self._get_target_compensation_at_time(elapsed_ms)

        return (
            target_x * self.multiplier,
            -target_y * self.multiplier,
        )

    def reset(self) -> None:
        """Reset the compensator state."""
        self._firing = False
        self._shot_start_time = 0.0
        self._applied_x = 0.0
        self._applied_y = 0.0


class RecoilManager:
    """
    Manages multiple weapon recoil patterns.

    Allows switching between weapons and loading patterns on demand.
    """

    def __init__(self, patterns_dir: str = "./patterns"):
        """
        Initialize the recoil manager.

        Args:
            patterns_dir: Directory containing pattern CSV files
        """
        self.patterns_dir = Path(patterns_dir)
        self.compensators: dict = {}
        self.active_weapon: Optional[str] = None
        self.multiplier: float = 1.0  # global default when no per-weapon value
        # Per-weapon overrides from multipliers.json (tools/calibrate_recoil.py).
        self.weapon_multipliers: dict = self._load_weapon_multipliers()

    def _load_weapon_multipliers(self) -> dict:
        """Read patterns/multipliers.json if present ({weapon: multiplier})."""
        path = self.patterns_dir / MULTIPLIERS_FILENAME
        if not path.exists():
            return {}
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            return {str(k): float(v) for k, v in data.items()}
        except Exception:
            return {}

    def _multiplier_for(self, weapon_name: str) -> float:
        """The calibrated per-weapon multiplier if one exists, else global."""
        return self.weapon_multipliers.get(weapon_name, self.multiplier)

    def load_pattern(self, weapon_name: str, csv_filename: str) -> None:
        """
        Load a recoil pattern for a weapon.

        Args:
            weapon_name: Name to identify this weapon
            csv_filename: CSV file name in patterns directory
        """
        csv_path = self.patterns_dir / csv_filename
        if csv_path.exists():
            self.compensators[weapon_name] = RecoilCompensator.from_csv(
                str(csv_path),
                self._multiplier_for(weapon_name),
            )

    def set_weapon(self, weapon_name: str) -> bool:
        """
        Set the active weapon - ALWAYS, whether or not it has a loaded
        pattern (a pistol/sniper/shotgun with no CSV is a perfectly valid
        "active weapon", just one with nothing to compensate).

        This matters: the old version only updated active_weapon when the
        new weapon HAD a compensator, silently leaving the PREVIOUS weapon
        active otherwise - so switching from e.g. AK-47 to a Glock kept
        applying the AK-47's recoil pattern to a pistol, since
        get_compensation() just checks self.active_weapon regardless of
        what the player is actually holding now. Unconditionally updating
        active_weapon means get_compensation() correctly returns (0, 0) for
        a weapon with no pattern, instead of one that's stale.

        Args:
            weapon_name: Name of the weapon to activate

        Returns:
            True if this weapon has a loaded pattern (has_pattern), False if
            it's now active but there's nothing to compensate.
        """
        if self.active_weapon and self.active_weapon in self.compensators:
            self.compensators[self.active_weapon].stop_firing()

        self.active_weapon = weapon_name
        return self.has_pattern(weapon_name)

    def has_pattern(self, weapon_name: str) -> bool:
        """Whether a recoil pattern is loaded for this weapon name."""
        return weapon_name in self.compensators

    def start_firing(self) -> None:
        """Start tracking recoil for active weapon."""
        if self.active_weapon and self.active_weapon in self.compensators:
            self.compensators[self.active_weapon].start_firing()

    def stop_firing(self) -> None:
        """Stop tracking recoil."""
        if self.active_weapon and self.active_weapon in self.compensators:
            self.compensators[self.active_weapon].stop_firing()

    def get_compensation(self) -> Tuple[float, float]:
        """Get current compensation for active weapon."""
        if self.active_weapon and self.active_weapon in self.compensators:
            return self.compensators[self.active_weapon].get_compensation()
        return (0.0, 0.0)

    def set_multiplier(self, multiplier: float) -> None:
        """Set the GLOBAL default multiplier. Weapons with a calibrated
        per-weapon override (multipliers.json) keep their own value."""
        self.multiplier = multiplier
        for name, comp in self.compensators.items():
            if name not in self.weapon_multipliers:
                comp.multiplier = multiplier

    def set_weapon_multiplier(self, weapon_name: str, multiplier: float) -> None:
        """Set (or override) one weapon's multiplier in memory and apply it to
        its loaded compensator. Used by tools/calibrate_recoil.py during a
        calibration sweep; persistence is the tool writing multipliers.json."""
        self.weapon_multipliers[weapon_name] = multiplier
        if weapon_name in self.compensators:
            self.compensators[weapon_name].multiplier = multiplier


# Default AK-47 pattern (from recoil.csv)
DEFAULT_AK47_PATTERN = [
    RecoilPattern(0, 0, 30),
    RecoilPattern(0, 0, 99),
    RecoilPattern(0.10497, -26.00426, 99),
    RecoilPattern(-2.49497, -29.9552, 99),
    RecoilPattern(-1.05429, -31.9007, 99),
    RecoilPattern(12.3244, -33.1178, 99),
    RecoilPattern(8.45939, -27.7364, 99),
    RecoilPattern(13.1337, -19.8188, 99),
    RecoilPattern(-16.9038, -15.1133, 99),
    RecoilPattern(-42.0762, 5.02222, 99),
    RecoilPattern(-23.1968, -9.1423, 99),
    RecoilPattern(13.4584, -7.82848, 99),
    RecoilPattern(-16.283, -1.73109, 99),
    RecoilPattern(-26.8526, 9.52371, 99),
    RecoilPattern(-2.44215, -5.35626, 99),
    RecoilPattern(37.232, -8.02386, 99),
    RecoilPattern(23.2809, -5.40851, 99),
    RecoilPattern(14.3236, -5.75076, 99),
    RecoilPattern(26.6208, 2.82855, 99),
    RecoilPattern(34.9165, 8.60448, 99),
    RecoilPattern(-19.1055, -5.58987, 99),
    RecoilPattern(5.08387, 0.156464, 99),
    RecoilPattern(-8.60053, -5.91907, 99),
    RecoilPattern(-9.06119, -2.09341, 99),
    RecoilPattern(20.3148, 2.80682, 99),
    RecoilPattern(6.87328, -5.38808, 99),
    RecoilPattern(-21.3522, -0.609879, 99),
    RecoilPattern(-33.0195, 2.71869, 99),
    RecoilPattern(-47.1704, 21.1572, 99),
    RecoilPattern(-14.4156, -0.197525, 109),
]


def create_ak47_compensator(multiplier: float = 1.0) -> RecoilCompensator:
    """test compensator with the default AK-47 pattern"""
    comp = RecoilCompensator(multiplier=multiplier)
    comp.pattern = DEFAULT_AK47_PATTERN.copy()
    return comp
