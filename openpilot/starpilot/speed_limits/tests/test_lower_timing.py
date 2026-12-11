"""Adopt lower limits early: Off, Seconds before, Distance before and Auto."""
from dataclasses import replace

import pytest

from openpilot.common.params import Params
from openpilot.starpilot.speed_limits import lower_timing as lt
from openpilot.starpilot.speed_limits.lower_timing import (
  AUTO_OFFSET_KEY, LOWER_DISTANCE_KEY, LOWER_MODE_KEY, UPSTREAM_RESPONSE, BrakeResponse, LowerMode, LowerTiming, offer_distance,
  start_distance,
)
from openpilot.starpilot.speed_limits.runtime_settings import ADVANCE_KEYS, parse, read_params
from openpilot.starpilot.ui.slc_policy_feature import LOWER_TIMING_KEYS, lower_timing_value, offset_label, policy_rows

MPH = 0.44704
DT = 0.05


def planner_law(target, speed, previous, response):
  """get_cruise_accel's braking toward a lower target: eased under an SLC cap (StarPilot planner), or plain."""
  error = target - speed
  if error < 0:
    error /= response.response_s
  wanted = min(max(error, -response.brake_mps2), 1.2)
  jerk = lt._cruise_jerk(speed)
  lower = previous - jerk * DT
  if response.onset_jerk is not None and previous > -response.onset_mps2:
    lower = max(lower, min(previous, 0.) - response.onset_jerk * DT)
  return min(max(wanted, lower), previous + jerk * DT)


def speed_at_point(start_mph, target_mph, response, offset_s=0):
  """Drive toward a lower boundary 480 m ahead, take the limit where Auto says, return the speed (mph) at the point."""
  start, target = start_mph * MPH, target_mph * MPH
  timing, boundary = LowerTiming(LowerMode.AUTO, offset_s=offset_s), 480.
  x, speed, command, taken = 0., start, 0., False
  delayed = [0.] * round(response.delay_s / DT)
  while x < boundary - offset_s * target:
    reach = offer_distance(timing, speed=speed, target=target, response=response)
    taken = taken or reach is not None and boundary - x <= reach
    command = planner_law(target if taken else start, speed, command, response)
    delayed.append(command)
    speed += delayed.pop(0) * DT
    x += speed * DT
  return speed / MPH


@pytest.mark.parametrize('response', [BrakeResponse(1.2), BrakeResponse(2.4), UPSTREAM_RESPONSE,
                                      replace(BrakeResponse(1.2), response_s=1.0, onset_jerk=None)])
@pytest.mark.parametrize('start,target', [(70, 50), (60, 40), (50, 30), (40, 30), (30, 20)])
def test_auto_is_down_to_the_new_limit_at_the_sign(start, target, response):
  assert speed_at_point(start, target, response) == pytest.approx(target, abs=0.7)


@pytest.mark.parametrize('offset_s', [3, -2])
def test_the_offset_moves_the_point_before_or_after_the_sign(offset_s):
  assert speed_at_point(60, 40, BrakeResponse(1.2), offset_s) == pytest.approx(40, abs=0.7)


def test_the_start_point_follows_speed_braking_and_planner():
  assert start_distance(25., 15., BrakeResponse(0.5)) > start_distance(25., 15., BrakeResponse(1.2)) > start_distance(
    25., 15., BrakeResponse(2.4)) > 0.
  assert start_distance(30., 15., BrakeResponse(1.2)) > start_distance(25., 15., BrakeResponse(1.2))
  assert start_distance(15.2, 15., BrakeResponse()) == 0., 'already there'
  assert start_distance(float('nan'), 15., BrakeResponse()) == 0.
  assert start_distance(25., 15., BrakeResponse(brake_mps2=0.)) == 0., 'an unusable response takes nothing early'


def test_offer_distance_follows_the_mode():
  response = BrakeResponse(1.2)
  assert offer_distance(LowerTiming(), speed=20., target=15., response=response) is None
  assert offer_distance(LowerTiming(LowerMode.SECONDS, 4), speed=20., target=15., response=response) == 80.
  assert offer_distance(LowerTiming(LowerMode.DISTANCE, distance_m=250), speed=20., target=15., response=response) == 250.
  assert offer_distance(LowerTiming(LowerMode.DISTANCE, distance_m=122), speed=20., target=15., response=response) == 122., '400 ft'
  auto = offer_distance(LowerTiming(LowerMode.AUTO), speed=20., target=15., response=response)
  assert auto == pytest.approx(start_distance(20., 15., response))
  before = offer_distance(LowerTiming(LowerMode.AUTO, offset_s=3), speed=20., target=15., response=response)
  assert before == pytest.approx(auto + 45.)
  assert offer_distance(LowerTiming(LowerMode.AUTO, offset_s=-5), speed=15.4, target=15., response=response) is None, (
    'a point after the sign reached without slowing before it: the limit is taken at the sign')
  assert offer_distance(LowerTiming(LowerMode.AUTO), speed=None, target=15., response=response) is None
  assert offer_distance(LowerTiming(LowerMode.AUTO), speed=20., target=None, response=response) is None


def test_saved_settings_select_the_lower_mode():
  assert parse({'SLCAdvanceLowerSeconds': 4}).advance_lower == LowerTiming(LowerMode.SECONDS, 4)
  assert parse({}).advance_lower.mode is LowerMode.OFF
  auto = parse({'SLCAdvanceLowerSeconds': 4, LOWER_MODE_KEY: 3, AUTO_OFFSET_KEY: -2})
  assert auto.advance_lower == LowerTiming(LowerMode.AUTO, 4, 200, -2) and auto.advance_lower_seconds == 0
  assert parse({LOWER_MODE_KEY: 1}).advance_lower_seconds == lt.DEFAULT_LOWER_SECONDS
  assert parse({LOWER_MODE_KEY: 2, LOWER_DISTANCE_KEY: 333}).advance_lower == LowerTiming(LowerMode.DISTANCE), 'unknown distance'
  assert parse({'SLCAdvanceLowerSeconds': 4, LOWER_MODE_KEY: None}).advance_lower.mode is LowerMode.OFF, 'unusable mode'


def test_saved_lower_timing_is_read_from_params(tmp_path):
  params = Params(str(tmp_path))
  params.put_bool('SpeedLimitController', True, block=True)
  params.put('SLCAdvanceLowerSeconds', 6, block=True)
  assert read_params(params).advance_lower == LowerTiming(LowerMode.SECONDS, 6)
  params.put(LOWER_MODE_KEY, 2, block=True)
  params.put(LOWER_DISTANCE_KEY, 244, block=True)
  assert read_params(params).advance_lower == LowerTiming(LowerMode.DISTANCE, 6, 244, 0)
  params.put(LOWER_MODE_KEY, 3, block=True)
  params.put(AUTO_OFFSET_KEY, -3, block=True)
  settings = read_params(params)
  assert settings.advance_lower == LowerTiming(LowerMode.AUTO, 6, 244, -3) and settings.advance_lower_seconds == 0
  with open(params.get_param_path(LOWER_MODE_KEY), 'wb') as stream:
    stream.write(b'broken')
  assert read_params(params).advance_lower.mode is LowerMode.OFF, 'shown as Invalid on the settings page, so Off'


def rows(saved, metric=False):
  values = {**saved, 'IsMetric': b'1' if metric else b'0'}

  def read_value(key):
    raw = values.get(key)
    return (raw.decode() if raw is not None else '0'), raw, True
  return {row.key: row for row in policy_rows(read_value, lambda key: True, allowed=True)}


def test_the_mode_row_shows_only_its_own_setting_below_it():
  off = rows({})
  assert off[LOWER_MODE_KEY].value == 'Off' and off[LOWER_MODE_KEY].choices == lt.LOWER_MODE_CHOICES
  assert not set(off) & {ADVANCE_KEYS[1], LOWER_DISTANCE_KEY, AUTO_OFFSET_KEY}
  legacy = rows({ADVANCE_KEYS[1]: b'5'})
  assert legacy[LOWER_MODE_KEY].value == 'Seconds before' and legacy[ADVANCE_KEYS[1]].value == '5 s'
  assert 'Off' not in legacy[ADVANCE_KEYS[1]].choices
  metric = rows({LOWER_MODE_KEY: b'2', LOWER_DISTANCE_KEY: b'250'}, metric=True)[LOWER_DISTANCE_KEY]
  assert metric.value == '250 m' and metric.choices[0] == '50 m' and metric.choices[-1] == '500 m'
  imperial = rows({LOWER_MODE_KEY: b'2', LOWER_DISTANCE_KEY: b'122'})[LOWER_DISTANCE_KEY]
  assert imperial.value == '400 ft' and imperial.choices == tuple(f'{feet} ft' for feet in range(200, 1601, 200))
  switched = rows({LOWER_MODE_KEY: b'2', LOWER_DISTANCE_KEY: b'250'})[LOWER_DISTANCE_KEY]
  assert switched.value == '820 ft' and switched.choices[0] == '820 ft', 'a metric distance keeps its value in feet'
  auto = rows({LOWER_MODE_KEY: b'3', AUTO_OFFSET_KEY: b'-2'})
  assert auto[AUTO_OFFSET_KEY].value == '2 s after the sign' and 'At the sign' in auto[AUTO_OFFSET_KEY].choices
  invalid = rows({LOWER_MODE_KEY: b'9'})
  assert invalid[LOWER_MODE_KEY].value == 'Invalid' and invalid[LOWER_MODE_KEY].repair_value == 'Off'


def test_every_choice_label_saves_its_own_number():
  assert [lower_timing_value(LOWER_MODE_KEY, label) for label in lt.LOWER_MODE_CHOICES] == [0, 1, 2, 3]
  assert lower_timing_value(LOWER_DISTANCE_KEY, '200 m') == lower_timing_value(LOWER_DISTANCE_KEY, '660 ft') == 200
  assert lower_timing_value(LOWER_DISTANCE_KEY, '1600 ft') == 488
  assert [lower_timing_value(AUTO_OFFSET_KEY, offset_label(s)) for s in lt.AUTO_OFFSETS_S] == list(lt.AUTO_OFFSETS_S)
  assert lower_timing_value(AUTO_OFFSET_KEY, 'nonsense') is None
  assert set(LOWER_TIMING_KEYS) == {LOWER_MODE_KEY, LOWER_DISTANCE_KEY, AUTO_OFFSET_KEY}


def test_auto_takes_the_lower_limit_at_its_start_point_through_the_runtime():
  from openpilot.starpilot.speed_limits.tests.test_advance import Drive
  drive = Drive()
  drive.runtime.update_advance(5, 0, lower_timing=LowerTiming(LowerMode.AUTO))
  # 20 m/s on a 20 m/s road with a 2 m/s offset toward a 15 m/s boundary: down to 17 m/s, StarPilot planner defaults.
  start = start_distance(20., 17., BrakeResponse())
  far = drive.tick(distance=start + 1.)
  assert not far.message.slcState.upcomingBoundaryId and far.result.ceiling.speed_mps == pytest.approx(22.)
  taken = drive.tick(distance=start - 1.)
  assert taken.message.slcState.acceptedIsPreview and taken.message.slcState.acceptedSpeedLimit == 15.
  assert taken.result.ceiling.speed_mps == pytest.approx(17.), 'the new limit applies in one step'


def test_distance_mode_takes_the_lower_limit_at_its_distance():
  from openpilot.starpilot.speed_limits.tests.test_advance import Drive
  drive = Drive()
  drive.runtime.update_advance(5, 0, lower_timing=LowerTiming(LowerMode.DISTANCE, distance_m=150))
  assert not drive.tick(distance=151.).message.slcState.upcomingBoundaryId
  taken = drive.tick(distance=150.)
  assert taken.message.slcState.acceptedIsPreview and taken.result.ceiling.speed_mps == pytest.approx(17.)
