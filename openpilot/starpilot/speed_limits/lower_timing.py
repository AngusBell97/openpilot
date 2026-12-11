"""How far before a lower mapped limit SLC takes it (Adopt lower limits early).

Off waits for the sign. Seconds before takes it the chosen seconds ahead at the current speed, Distance before the
chosen distance ahead. Auto takes it where slowing has to start for the car to be down to the new limit at the sign
(or the chosen number of seconds before or after it): from the current speed, the new limit plus its offset and how
the planner brakes toward a lower limit. The point is worked out again every frame until the limit is taken; then the
new limit applies in one step and the planner slows as it always does.

The distance needed is found by stepping through the planner's own braking rule (get_cruise_accel) after the target
steps down: the request is the speed error divided by the planner's response time, no more than its braking allowance
(personality, braking response, traffic), reached and released at its jerk limits (the StarPilot planner eases the
first 0.3 m/s^2 in at 0.15 m/s^3), after the actuator delay. Within ARRIVED_MPS of the target counts as there.
"""
import math
from functools import lru_cache
from dataclasses import dataclass
from enum import IntEnum


class LowerMode(IntEnum):
  OFF = 0
  SECONDS = 1
  DISTANCE = 2
  AUTO = 3


LOWER_MODE_KEY = 'SLCAdvanceLowerMode'
LOWER_DISTANCE_KEY = 'SLCAdvanceLowerDistance'
AUTO_OFFSET_KEY = 'SLCAdvanceLowerAutoOffset'
LOWER_MODE_CHOICES = ('Off', 'Seconds before', 'Distance before', 'Auto')
LOWER_SECONDS = range(1, 11)
DEFAULT_LOWER_SECONDS = 3
# Maps previews a boundary at most 500 m ahead (mapd previewHorizonM). Distances are saved in metres; the imperial
# choices are whole hundreds of feet.
LOWER_DISTANCES_M = tuple(range(50, 501, 50))
LOWER_DISTANCES_FT = tuple(range(200, 1601, 200))
FEET_TO_SAVED_M = {feet: round(feet * 0.3048) for feet in LOWER_DISTANCES_FT}
SAVED_DISTANCES_M = tuple(sorted({*LOWER_DISTANCES_M, *FEET_TO_SAVED_M.values()}))
DEFAULT_LOWER_DISTANCE_M = 200
# Seconds at the new speed: positive reaches it before the sign, negative after.
AUTO_OFFSETS_S = tuple(range(-5, 11))
DEFAULT_AUTO_OFFSET_S = 0
ARRIVED_MPS = 0.2  # within this of the target counts as down to it (under half a mph, under 1 km/h)
STEP_S = 0.1
MAX_STEPS = 1200
_CRUISE_JERK_BP = (0., 10., 25., 40.)
_CRUISE_JERK = (1.6, 1.2, .8, .6)


@dataclass(frozen=True)
class BrakeResponse:
  """How a planner brakes when its cruise target steps down (StarPilot planner below an SLC cap by default)."""
  brake_mps2: float = 0.5  # most deceleration it will ask for (positive)
  response_s: float = 2.0  # it divides a negative speed error by this
  onset_jerk: float | None = 0.15  # braking builds this gently up to onset_mps2 (None: ordinary jerk from zero)
  onset_mps2: float = 0.3
  delay_s: float = 0.3  # longitudinal actuator delay


# The upstream planner, a StarPilot planner following SET (Tesla set-speed rule) and a car's own cruise: the speed
# error itself, without the eased onset.
UPSTREAM_RESPONSE = BrakeResponse(1.2, 1.0, None)
# A car's own cruise control following SET (button cruise): assumed, it does not report how it brakes.
STOCK_CRUISE_RESPONSE = BrakeResponse(1.0, 1.0, None, delay_s=0.5)


@dataclass(frozen=True)
class LowerTiming:
  mode: LowerMode = LowerMode.OFF
  seconds: int = DEFAULT_LOWER_SECONDS
  distance_m: int = DEFAULT_LOWER_DISTANCE_M
  offset_s: int = DEFAULT_AUTO_OFFSET_S


def _finite(*values) -> bool:
  return all(type(value) in (int, float) and math.isfinite(value) for value in values)


def _cruise_jerk(speed: float) -> float:
  for (x0, x1), (y0, y1) in zip(zip(_CRUISE_JERK_BP, _CRUISE_JERK_BP[1:]), zip(_CRUISE_JERK, _CRUISE_JERK[1:]), strict=True):
    if speed <= x1:
      return y0 + (y1 - y0) * (min(max(speed, x0), x1) - x0) / (x1 - x0)
  return _CRUISE_JERK[-1]


def response_valid(response: object) -> bool:
  return (isinstance(response, BrakeResponse) and _finite(response.brake_mps2, response.response_s, response.onset_mps2, response.delay_s) and
          0.1 <= response.brake_mps2 <= 4.0 and 0.2 <= response.response_s <= 5.0 and 0. <= response.delay_s <= 2.0 and
          (response.onset_jerk is None or _finite(response.onset_jerk) and response.onset_jerk > 0.))


@lru_cache(maxsize=64)
def _slowing_distance(speed: float, target: float, response: BrakeResponse) -> float:
  # The car does what the planner asked one actuator delay ago.
  distance, accel, delayed = 0., 0., [0.] * round(response.delay_s / STEP_S)
  for _ in range(MAX_STEPS):
    if speed <= target + ARRIVED_MPS:
      break
    wanted = max((target - speed) / response.response_s, -response.brake_mps2)
    jerk = _cruise_jerk(speed)
    lower = accel - jerk * STEP_S
    if response.onset_jerk is not None and accel > -response.onset_mps2:
      lower = max(lower, min(accel, 0.) - response.onset_jerk * STEP_S)
    accel = min(max(wanted, lower), accel + jerk * STEP_S)
    delayed.append(accel)
    actual = delayed.pop(0)
    distance += (speed + actual * STEP_S / 2.) * STEP_S
    speed += actual * STEP_S
  return distance


def start_distance(speed: float, target: float, response: BrakeResponse) -> float:
  """Road the planner takes to slow from speed to within ARRIVED_MPS of target after the target steps down."""
  if not _finite(speed, target) or target <= 0. or speed - target <= ARRIVED_MPS or not response_valid(response):
    return 0.
  # Rounded so a steady speed reuses the last answer (0.1 m/s moves the result by well under a metre).
  return _slowing_distance(round(speed, 1), round(target, 2), response)


def offer_distance(timing: LowerTiming, *, speed: float | None, target: float | None, response: BrakeResponse) -> float | None:
  """How far before a lower boundary its limit may be taken; None takes nothing early."""
  if speed is None or not _finite(speed) or speed <= 0.:
    return None
  if timing.mode is LowerMode.SECONDS:
    return speed * timing.seconds if timing.seconds in LOWER_SECONDS else None
  if timing.mode is LowerMode.DISTANCE:
    return float(timing.distance_m) if timing.distance_m in SAVED_DISTANCES_M else None
  if timing.mode is not LowerMode.AUTO or target is None or not _finite(target) or target <= 0. or not response_valid(response):
    return None
  # A point after the sign that the car can only reach by slowing after it: the limit is taken at the sign as usual.
  distance = start_distance(speed, target, response) + timing.offset_s * target
  return distance if distance > 0. else None
