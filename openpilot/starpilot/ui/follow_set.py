"""Set Following Distance to Current: a button that makes the active personality's Custom following curve aim for the
follow time the car is holding now, at this speed.

The follow time is measured as the Actual/Target Lead Time widget measures it (lead_follow.follow_time_s), and rounded to
the 0.1 s the widget shows. The two Custom following points either side of the current speed (30 and 40 mph at 35 mph)
move by the same amount, so the curve reads the new time at this speed. Working outwards from them, any other point is
pulled in only as far as needed to keep every 10 mph step within STEP_LIMIT_S; points already within it stay as they
are. Nothing else in the saved profiles changes, and nothing changes unless that personality's Following is Custom.
"""
from __future__ import annotations

import time
from dataclasses import dataclass

from opendbc.car.structs import car
from openpilot.starpilot.favorites.actions import FOLLOW_SET, FOLLOW_SET_LABEL as LABEL
from openpilot.starpilot.longitudinal.profile_document import (
  CURVE_BOUNDS, FOLLOWING_SPEEDS_MPH, PERSONALITY_PROFILES_PARAM, active_personality_id, is_truck_fingerprint,
  serialize_personality_profiles, update_personality_profile,
)
from openpilot.starpilot.longitudinal.profile_preferences import read_document_value, read_master_value
from openpilot.starpilot.saved_document import commit_exact
from openpilot.starpilot.ui.lead_follow import follow_time_s
from openpilot.starpilot.ui.onroad_state import AlertSize, OnroadAlert, conditional_lead_from_message

__all__ = ("FOLLOW_SET", "LABEL", "FollowSetNotice", "fit_curve", "follow_set_action", "set_following_to_current")

ALERT_TYPE = "followingSet/warning"
# A refusal reads like the personality and drive mode notices; a table of changed points stays up longer to be read.
NOTICE_NS = 1_500_000_000
TABLE_NOTICE_NS = 3_000_000_000
TABLE_ROW_NS = 300_000_000
MAX_NOTICE_NS = 6_000_000_000
# The most the following time may change between neighbouring 10 mph points (Angus, 5 Dec 2026). Dom's own following
# presets change 0.08-0.15 s per 10 mph.
STEP_LIMIT_S = 0.2
MPH_TO_MS = 0.44704
NAMES = {"traffic": "Traffic", "aggressive": "Aggressive", "standard": "Standard", "relaxed": "Relaxed"}
NOT_CHANGED = "Not changed"


@dataclass(frozen=True)
class FollowSetResult:
  applied: bool
  title: str
  subtitle: str
  # Each changed point: (speed in mph, old seconds, new seconds), slowest first.
  rows: tuple[tuple[int, float, float], ...] = ()


def _clamp(value: float) -> float:
  low, high = CURVE_BOUNDS["following"]
  return min(max(value, low), high)


def _ease(points: list[float], low: int, high: int) -> list[float]:
  """Working outwards from the set points low..high, pull each other point only as far as needed so no 10 mph step is
  more than STEP_LIMIT_S. A point already within the limit of its inner neighbour keeps its value."""
  for index in range(high + 1, len(points)):
    inner = points[index - 1]
    points[index] = round(_clamp(min(max(points[index], inner - STEP_LIMIT_S), inner + STEP_LIMIT_S)), 2) \
      if abs(points[index] - inner) > STEP_LIMIT_S + 1e-9 else points[index]
  for index in range(low - 1, -1, -1):
    inner = points[index + 1]
    points[index] = round(_clamp(min(max(points[index], inner - STEP_LIMIT_S), inner + STEP_LIMIT_S)), 2) \
      if abs(points[index] - inner) > STEP_LIMIT_S + 1e-9 else points[index]
  return points


def fit_curve(curve: list[float], speed_mph: float, target: float) -> list[float]:
  """The Custom following curve with the points either side of speed_mph moved so it reads target at that speed, and the
  rest eased (_ease) so no 10 mph step changes by more than STEP_LIMIT_S.

  Both points move by the same amount, keeping the slope between them. If one would pass the editor's limits it stops
  there and the other moves further, so this speed still reads the target. At or over the top speed point only that
  point is set (the curve is flat beyond it)."""
  points = [float(value) for value in curve]
  target = _clamp(target)
  speeds = FOLLOWING_SPEEDS_MPH
  speed_mph = max(float(speed_mph), float(speeds[0]))
  if speed_mph >= speeds[-1]:
    points[-1] = round(target, 2)
    return _ease(points, len(points) - 1, len(points) - 1)
  low = max(index for index in range(len(speeds) - 1) if speeds[index] <= speed_mph)
  high = low + 1
  t = (speed_mph - speeds[low]) / float(speeds[high] - speeds[low])
  current = points[low] + t * (points[high] - points[low])
  delta = target - current
  wanted_low, wanted_high = points[low] + delta, points[high] + delta
  value_low, value_high = _clamp(wanted_low), _clamp(wanted_high)
  if value_low != wanted_low and t > 0:
    value_high = _clamp((target - (1 - t) * value_low) / t)
  elif value_high != wanted_high and t < 1:
    value_low = _clamp((target - t * value_high) / (1 - t))
  points[low], points[high] = round(value_low, 2), round(value_high, 2)
  return _ease(points, low, high)


def set_following_to_current(params, cp, *, personality: int, traffic_mode: bool, lead, v_ego: float | None,
                             metric: bool, authorized=lambda: True) -> FollowSetResult:
  """Save the active personality's Custom following curve so it aims for the current follow time at this speed."""
  measured = follow_time_s(lead.distance_m if lead is not None else None, v_ego)
  if lead is None:
    return FollowSetResult(False, NOT_CHANGED, "No lead car")
  if measured is None or v_ego is None:
    return FollowSetResult(False, NOT_CHANGED, "Too slow to measure")
  name = active_personality_id(bool(traffic_mode), personality)
  if name is None:
    return FollowSetResult(False, NOT_CHANGED, "No driving personality")
  master = read_master_value(params)
  saved = read_document_value(params)
  document = saved.value if saved.valid and isinstance(saved.value, dict) else None
  if not (master.valid and master.value is True) or document is None or not document.get("enabled"):
    return FollowSetResult(False, NOT_CHANGED, "Custom Following and Jerk is off")
  config = document["profiles"][name]["following"]
  if config["preset"] != "custom" or not config["curve"]:
    return FollowSetResult(False, NOT_CHANGED, f"{NAMES[name]} Following is not Custom")

  ev = bool(cp is not None and cp.transmissionType == car.CarParams.TransmissionType.direct)
  truck = bool(cp is not None and is_truck_fingerprint(str(cp.carFingerprint)) and not ev)
  target = _clamp(round(measured, 1))
  speed = round(v_ego * 3.6) if metric else round(v_ego / MPH_TO_MS)
  title = NAMES[name]
  subtitle = f"{target:.1f}s at {speed} {'km/h' if metric else 'mph'}"
  curve = fit_curve(config["curve"], v_ego / MPH_TO_MS, target)
  rows = tuple((int(speed_mph), float(before), float(after))
               for speed_mph, before, after in zip(FOLLOWING_SPEEDS_MPH, config["curve"], curve, strict=True) if before != after)
  if not rows:
    return FollowSetResult(True, title, f"Already {subtitle}")
  try:
    updated = update_personality_profile(document["profiles"], name, "following", "custom", curve, ev, truck)
    raw = serialize_personality_profiles(updated, ev, truck, enabled=document["enabled"],
                                         selected_acceleration_profile=document["selectedAccelerationProfile"],
                                         selected_deceleration_profile=document["selectedDecelerationProfile"],
                                         extra_stopped_gap_m=document.get("extraStoppedGapM", 0.0))
  except (KeyError, TypeError, ValueError):
    return FollowSetResult(False, NOT_CHANGED, "Saved following settings are invalid")
  result = commit_exact(params, key=PERSONALITY_PROFILES_PARAM, max_bytes=65536, raw=raw.encode(), expected=saved.raw,
                        authorized=authorized, temp_prefix=".follow-set-")
  if not (result.committed and result.verified):
    return FollowSetResult(False, NOT_CHANGED, "Could not save")
  return FollowSetResult(True, title, subtitle, rows)


class FollowSetNotice:
  """The press's result on screen, in the personality and drive mode notices' place: the personality and the time set,
  then each changed point's old and new time (onroad_alerts draws that table), or "Not changed" and why. A table stays
  up 3 s plus 0.3 s a point, at most 6 s; a line without one 1.5 s. Real alerts always win."""

  def __init__(self) -> None:
    self._until_ns = 0
    self._result = FollowSetResult(False, "", "")

  def show(self, result: FollowSetResult, now_ns: int) -> None:
    self._result = result
    duration = min(TABLE_NOTICE_NS + TABLE_ROW_NS * len(result.rows), MAX_NOTICE_NS) if result.rows else NOTICE_NS
    self._until_ns = now_ns + duration

  def update(self, native_alert: OnroadAlert, *, now_ns: int, started: bool) -> OnroadAlert:
    if not started:
      self._until_ns = 0
    if native_alert.size != AlertSize.NONE or not 0 <= self._until_ns - now_ns <= MAX_NOTICE_NS:
      return native_alert
    return OnroadAlert(AlertSize.MID, self._result.title, self._result.subtitle, alert_type=ALERT_TYPE,
                       rows=self._result.rows)


def follow_set_action(session, drive):
  """The button action: available while driving with longitudinal control, like Cycle Driving Personality. A press
  that cannot set the distance still shows why."""
  from openpilot.starpilot.favorites.state import FavoriteAction
  from openpilot.selfdrive.ui.ui_state import ui_state
  from openpilot.starpilot.ui.runtime_snapshot import display_message
  from openpilot.starpilot.ui.shell import ShellMode

  def allowed():
    return bool(session._favorite_authority(allow_personality_notice=True) and
                ui_state.CP is not None and ui_state.has_longitudinal_control and not ui_state.params.get_bool("SafeMode"))

  def invoke():
    if not allowed():
      return False
    now_ns = time.monotonic_ns()
    state = session.snapshot(ShellMode.ONROAD).onroad
    display_car = display_message(ui_state.sm, "carState", now_ns, after_frame=ui_state.started_frame)
    radar = display_message(ui_state.sm, "radarState", now_ns, after_frame=ui_state.started_frame)
    car_valid = bool(display_car is not None and getattr(display_car, "canValid", False) and
                     not getattr(display_car, "canTimeout", True))
    lead = conditional_lead_from_message(radar) if car_valid and radar is not None else None
    result = set_following_to_current(ui_state.params, ui_state.CP, personality=state.personality,
                                      traffic_mode=state.traffic_mode, lead=lead,
                                      v_ego=float(display_car.vEgo) if car_valid else None, metric=state.metric,
                                      authorized=allowed)
    # The Target number re-reads the saved curve within a second (ProfileHost.REFRESH_NS), as the planner does.
    session.adapter.follow_set_notice.show(result, time.monotonic_ns())
    return result.applied

  available = allowed()
  return FavoriteAction(FOLLOW_SET, LABEL, available=available,
                        reason="" if available else "Longitudinal control required",
                        token=repr((drive, available)), invoke=invoke)
