"""Traffic Light Start Assist: get the wheels turning sooner when the model pulls away from a full stop with no car ahead
(Angus, 5-6 Dec 2026).

In Experimental, a full stop the model holds with no car within 20 m is taken to be a traffic light or stop sign, on
any car. When the model lets go, a floor is put under its request just big enough to get the car rolling at once:

  floor = FLOOR * strength, held until the car reaches 1 mph (or 1.5 s at most), then faded out over 0.5 s

100 % strength = a 0.7 m/s^2 floor. It only cuts the time from the model letting go to the wheels turning: it never
multiplies the model's request, never lifts the acceleration limits and is gone within 2 s, so the model (with the
usual End to End boost) drives the rest of the pull-away. It never lowers the End to End request and never overrides a
lead, a stop or a driver input: the planner still takes the lowest of its candidates. Separate from Faster Takeoffs.

It does not run (or stops) with the indicator on, a car within 20 m, the model asking to stop or slow, the accelerator
or brake pressed, or anything that blocks the End to End boost.

Start on Red + Amber (Angus, 8 Dec 2026): in the UK the lamps go red + amber for about 2 s before green, and the model's
plan (its predicted speed 3.5 s ahead) often steps up within 0.1-0.5 s of the amber lighting, about 2 s before its own
request lets go. Its request and stop flag ignore red + amber, and on plain red the plan also jumps to "go" now and then,
so the plan alone (bfayers' green-light launch, sunnypilot 8a24f3f3ba) would start on plain red. What told the two apart
on 22 logged front-of-queue lights: the plan's 3.5 s speed jumps at least JUMP_MPS above its average over the previous
second while the plan's distance spread at 3.5 s stays at or under SPREAD_M, staying at least SMALL_HOLD_MPS up for
SMALL_HOLD_S (two frames: drops one-frame plain-red blips like c6 -4.47; 8 of 21 red + amber starts caught, none on
plain red; the margin is thin, see queue-start/GREEN-LIGHT-LAUNCH.md), or the jump is at least BIG_JUMP_MPS at any
spread, staying at least BIG_HOLD_MPS up for BIG_HOLD_S (the hold drops the plain-red big jump at be 10, where another
signal at the junction changed and the plan fell back after 0.45 s), or a medium jump (MID_*, spread up to MID_SPREAD_M,
held MID_HOLD_S; added for the first drive's red + amber, route c6: +1.58 m/s, spread 1.85, missed by both others). When either fires at a stop held at least
CREEP_HOLD_S the car rolls forward like a driver easing off the brake at amber: up to CREEP_MPS (about 1.5 mph), with the
push ending after CREEP_M of travel, the model's stop flag cleared, until the model lets go at the green (then the
normal floor above, or the creep's own push fading out, hands over to the model). If the model has not let go within CREEP_MAX_S (or it brakes hard, or a car comes
within 20 m) the creep ends and the model's stop flag is held on until the car is stopped again (STOP_HOLD_MAX_S at most):
modeld only raises that flag below 0.3 m/s, so without the hold a failed creep would only be slowed by the model's
request. Both parts run under the one Traffic Light Start Assist switch.
"""
import math
from collections import deque

import numpy as np

from openpilot.common.swaglog import cloudlog
from openpilot.starpilot.saved_source import read_saved

KEY = 'TrafficLightStartAssist'
STRENGTH_KEY = 'TrafficLightStartAssistStrength'
MIN_STRENGTH_PERCENT = 10.0
MAX_STRENGTH_PERCENT = 200.0
DEFAULT_STRENGTH_PERCENT = 100.0

FLOOR = 0.7          # m/s^2 at 100 %
ROLLING_MPS = 0.45   # 1 mph: the car is rolling, the floor starts to fade
ROLL_MAX_S = 1.5     # s after the model let go: fade from here even if the car is not rolling yet
FADE_S = 0.5         # s to fade the floor out once rolling
CLEAR_M = 20.0       # no car this close at the release or while it runs
ARM_STOP_S = 1.0     # the model has held the car stopped this long
RELEASE_GRACE_S = 0.2  # stays armed this long after the stop flag clears with the car still: the request often turns
                       # positive a frame or two later (ad 11: flag clears +0.12 s after green, request > 0 at +0.17 s;
                       # 0.10 s at most on 22 logged lights)
STOPPED_MPS = 0.1

# Start on Red + Amber
T_IDXS = np.array([10.0 * (i / 32) ** 2 for i in range(33)])    # ModelConstants.T_IDXS
T_IDXS_MPC = np.array([10.0 * (i / 12) ** 2 for i in range(13)])  # long_mpc.T_IDXS, the grid bfayers reads the plan on
PLAN_T = 3.5           # s ahead the plan's speed and distance spread are read
JUMP_MPS = 0.53        # plan speed at 3.5 s above its average over the previous HISTORY frames
SPREAD_M = 1.68        # plan distance spread (position.xStd) at 3.5 s at or under this
SMALL_HOLD_MPS = 0.3   # ... then staying this far above the speed before the jump ...
SMALL_HOLD_S = 0.1     # ... for two frames (the jump frame and the next). c6 8 Dec: a one-frame +0.69 on plain red
BIG_JUMP_MPS = 3.0     # or a jump this big at any spread (ad 11: +3.16 at the red + amber onset, spread 3.21) ...
BIG_HOLD_MPS = 1.5     # ... that then stays at least this far above the speed before it (frozen at the jump) ...
BIG_HOLD_S = 0.6       # ... for this long, counting the jump frame. ad 11 stayed up 0.80 s; the plain-red jump at
                       # be 10 (-15.0 s, another signal changing) dropped back after 0.45 s
MID_JUMP_MPS = 1.4     # or a medium jump (c6 8 Dec: +1.58 at the red + amber onset) ...
MID_SPREAD_M = 1.9     # ... with the spread this low at the jump (c6 1.85; nearest plain red aa 13 2.01, be 10 2.24) ...
MID_HOLD_MPS = 1.2     # ... staying this far above the speed before it ...
MID_HOLD_S = 0.3       # ... for this long (c6 0.3 s at -1.72). None of 23 front lights / 51 behind-car stops on plain red
HELD_JUMPS = ((JUMP_MPS, SPREAD_M, SMALL_HOLD_MPS, SMALL_HOLD_S), (BIG_JUMP_MPS, math.inf, BIG_HOLD_MPS, BIG_HOLD_S), (MID_JUMP_MPS, MID_SPREAD_M, MID_HOLD_MPS, MID_HOLD_S))
HISTORY = 20           # model frames (1 s at 20 Hz), all taken at the held stop
CREEP_MPS = 0.7        # creep speed until the model lets go (about 1.5 mph, walking pace)
CREEP_GAIN = 2.5       # m/s^2 of floor per m/s below CREEP_MPS (enough to hold the creep speed, not just get rolling)
CREEP_M = 1.0          # the push ends after this much travel; the car then eases off on the model's request
CREEP_HOLD_S = 3.0     # the model has held the stop this long before a creep (all 8 logged hits had 3.2 s or more)
CREEP_ACCEL = 0.8      # largest creep floor, m/s^2
CREEP_RAMP_S = 0.3     # the creep floor builds up over this long, so the start is not a step
CREEP_MAX_S = 2.5      # red + amber lasts about 2 s; no release by then = it was not red + amber, stop again
CREEP_ABORT_REQUEST = -1.0  # the model braking this hard during the creep means it sees something: stop at once. While
                            # rolling on red its ordinary "stop here" request is about -0.3 to -0.45, so the bar is lower
CREEP_AGAIN_MPS = 2.0  # after a creep that ended without a green, no second creep until the car has passed this speed
STOP_HOLD_MAX_S = 3.0  # after a creep that ended without a green: hold the model's stop flag on at most this long


def plan_speed_at(speeds) -> float:
  """The plan's speed PLAN_T ahead, read through the MPC grid the same way as the logged analysis."""
  return float(np.interp(PLAN_T, T_IDXS_MPC, np.interp(T_IDXS_MPC, T_IDXS, speeds)))


def car_within(radar_state, distance_m: float = CLEAR_M) -> bool:
  return any(lead.present and lead.dRel < distance_m for lead in (radar_state.leadOne, radar_state.leadTwo))


class StartAssist:
  def __init__(self, dt: float):
    self.dt = dt
    self.stopped_s = 0.0
    self.since: float | None = None   # seconds since the model let go, while it runs
    self.rolled: float | None = None  # self.since when the floor started to fade
    self.creep_s: float | None = None  # seconds since Start on Red + Amber fired, while creeping before the model lets go
    self.creep_m = 0.0                 # metres travelled since the creep started
    self.plan_history: deque[float] = deque(maxlen=HISTORY)
    self.watch: list[list[float] | None] = [None] * len(HELD_JUMPS)  # per HELD_JUMPS tier: [plan speed before the
                                                                      # jump, seconds it has stayed up], while waiting
    self.creep_spent = False           # a creep already ran at this stop; set until the car drives off
    self.creep_min_request = math.inf  # lowest model request during the creep, logged at the end
    self.release_wait = 0.0            # seconds since the stop flag cleared with the car still, before the request > 0
    self.stop_hold_s: float | None = None  # seconds since a creep ended without a green, while the stop is held on
    self.go_floor: float | None = None     # floor the fade starts from after a creep hands over at the green

  @property
  def active(self) -> bool:
    return self.since is not None or self.creep_s is not None

  @property
  def creeping(self) -> bool:
    """True while creeping on red + amber: the planner clears the model's stop flag for the End to End candidate."""
    return self.creep_s is not None

  @property
  def holding_stop(self) -> bool:
    """True after a creep ended without a green, until the car is stopped: the planner sets the End to End stop flag."""
    return self.stop_hold_s is not None

  def creep_floor(self, v_ego: float) -> float:
    if self.creep_m >= CREEP_M:
      return 0.0
    ramp = min(1.0, ((self.creep_s or 0.0) + self.dt) / CREEP_RAMP_S)
    return ramp * min(CREEP_ACCEL, max(0.0, CREEP_GAIN * (CREEP_MPS - v_ego)))

  def reset(self, reason: str | None = None, v_ego: float = 0.0):
    failed_creep = self.creep_s is not None and reason not in (None, 'green', 'pedal')
    if reason is None:
      self.creep_spent = False  # new drive
      self.stop_hold_s = None
    if self.active and reason is not None:
      cloudlog.event('traffic_light_start_assist', state='end', reason=reason,
                     seconds=round(self.since if self.since is not None else self.creep_s, 2),
                     phase='creep' if self.creep_s is not None else 'go', v_ego=round(float(v_ego), 2),
                     **({'min_request': round(self.creep_min_request, 2), 'metres': round(self.creep_m, 2)}
                        if self.creep_s is not None else {}))
    self.stopped_s = 0.0
    self.release_wait = 0.0
    self.since = None
    self.rolled = None
    self.creep_s = None
    self.creep_m = 0.0
    self.creep_min_request = math.inf
    self.go_floor = None
    self.clear_history()
    if failed_creep and math.isfinite(v_ego) and v_ego >= STOPPED_MPS:
      self.stop_hold_s = 0.0

  def red_amber(self, model) -> tuple[bool, float, float]:
    """(fires, jump, spread) for this model frame. Call once per frame while held at the stop; it keeps the history."""
    speeds, spreads = model.velocity.x, model.position.xStd
    if len(speeds) != len(T_IDXS) or len(spreads) != len(T_IDXS):
      self.clear_history()
      return False, math.nan, math.nan
    v35 = plan_speed_at(speeds)
    spread = float(np.interp(PLAN_T, T_IDXS, spreads))
    full = len(self.plan_history) == HISTORY
    jump = v35 - sum(self.plan_history) / len(self.plan_history) if full else math.nan
    self.plan_history.append(v35)
    if not (full and math.isfinite(jump) and math.isfinite(spread)):
      self.watch = [None] * len(HELD_JUMPS)
      return False, jump, spread
    fired = None
    for i, (jump_min, spread_max, hold_mps, hold_s) in enumerate(HELD_JUMPS):
      w = self.watch[i]
      if w is None and jump >= jump_min and spread <= spread_max:
        w = self.watch[i] = [v35 - jump, 0.0]
      if w is not None:
        if v35 >= w[0] + hold_mps:
          w[1] += self.dt
          if w[1] >= hold_s - 1e-6 and fired is None:
            fired = v35 - w[0]
        else:
          self.watch[i] = None  # it dropped back: not a go
    if fired is not None:
      return True, fired, spread
    return False, jump, spread

  def clear_history(self):
    self.plan_history.clear()
    self.watch = [None] * len(HELD_JUMPS)

  def step(self, sm, *, scale: float, eligible: bool, creep_ok: bool = True) -> bool:
    """Once a planner cycle. True while the assist runs this cycle (the switch is on when scale > 0);
    creep_ok = nothing blocked a creep on the planner's last cycle (so a creep is not started only to be cancelled)."""
    cs, model = sm['carState'], sm['modelV2']
    action = model.action
    v_ego, request = float(cs.vEgo), float(action.desiredAcceleration)
    if math.isfinite(v_ego) and v_ego > CREEP_AGAIN_MPS:
      self.creep_spent = False
    if self.stop_hold_s is not None:
      self.stop_hold_s += self.dt
      if not math.isfinite(v_ego) or v_ego < STOPPED_MPS or cs.gasPressed or self.stop_hold_s >= STOP_HOLD_MAX_S:
        self.stop_hold_s = None
    if not (scale > 0.0 and eligible and math.isfinite(v_ego) and math.isfinite(request)):
      self.reset('off' if scale <= 0.0 else 'blocked', v_ego)
      return False
    if cs.gasPressed or cs.brakePressed:
      self.reset('pedal', v_ego)
      return False
    if cs.leftBlinker or cs.rightBlinker:
      self.reset('indicator', v_ego)
      return False

    if self.creep_s is not None:
      self.creep_s += self.dt
      self.creep_m += max(0.0, v_ego) * self.dt
      self.creep_min_request = min(self.creep_min_request, request)
      if car_within(sm['radarState']):
        self.reset('car within 20 m', v_ego)
      elif request < CREEP_ABORT_REQUEST:
        self.reset('model braking', v_ego)
      elif not action.shouldStop and request > 0.0:
        # The model let go (green). Not yet rolling: the normal floor. Already rolling: the creep floor fades out over
        # FADE_S (the model's first positive requests are small, so dropping it at once would sag)
        cloudlog.event('traffic_light_start_assist', state='start', request=round(request, 2), strength=round(scale, 2),
                       after_creep=round(self.creep_s, 2), metres=round(self.creep_m, 2), v_ego=round(v_ego, 2))
        if v_ego >= ROLLING_MPS:
          self.go_floor = min(self.creep_floor(v_ego), FLOOR * scale)
          self.rolled = 0.0
        self.creep_s = None
        self.creep_m = 0.0
        self.since = 0.0
      elif self.creep_s >= CREEP_MAX_S:
        self.reset('no green', v_ego)
      return self.active

    if self.since is None:
      if v_ego < STOPPED_MPS and action.shouldStop:
        self.stopped_s += self.dt
        self.release_wait = 0.0
        fires, jump, spread = self.red_amber(model)
        if fires and self.stopped_s >= CREEP_HOLD_S and not self.creep_spent and not car_within(sm['radarState']):
          if creep_ok:
            self.creep_s = 0.0
            self.creep_m = 0.0
            self.creep_spent = True
            cloudlog.event('traffic_light_start_assist', state='creep', jump=round(jump, 2), spread=round(spread, 2),
                           request=round(request, 2))
            return True
        return False
      armed = self.stopped_s >= ARM_STOP_S and self.release_wait <= RELEASE_GRACE_S
      if armed and v_ego < STOPPED_MPS and not action.shouldStop and request > 0.0 and not car_within(sm['radarState']):
        self.stopped_s = 0.0
        self.release_wait = 0.0
        self.since = 0.0
        cloudlog.event('traffic_light_start_assist', state='start', request=round(request, 2), strength=round(scale, 2))
        return True
      if armed and v_ego < STOPPED_MPS:
        # still at the stop, flag cleared, request not positive yet: stay armed a moment (a one-frame flicker of the
        # stop flag keeps the red + amber history too)
        self.release_wait += self.dt
      else:
        self.stopped_s = 0.0
        self.release_wait = 0.0
        self.clear_history()
      return False

    self.since += self.dt
    if self.rolled is None and (v_ego >= ROLLING_MPS or self.since >= ROLL_MAX_S):
      self.rolled = self.since
    if action.shouldStop or request < 0.0:
      self.reset('model slowing', v_ego)
    elif car_within(sm['radarState']):
      self.reset('car within 20 m', v_ego)
    elif self.rolled is not None and self.since - self.rolled >= FADE_S:
      self.reset('done', v_ego)
    return self.active

  def request(self, scale: float, v_ego: float = 0.0) -> float | None:
    """The floor to put under the End to End candidate, or None when not running."""
    if self.creep_s is not None:
      # past CREEP_M no floor at all (a 0 floor would hold the creep speed): the model's request eases the car off
      return None if self.creep_m >= CREEP_M else self.creep_floor(v_ego)
    if self.since is None:
      return None
    k = 1.0 if self.rolled is None else max(0.0, 1.0 - (self.since - self.rolled) / FADE_S)
    return (FLOOR * scale if self.go_floor is None else self.go_floor) * k


class StartAssistPreferences:
  """The switch and strength, read at most once a second. sample() gives the strength as a fraction, 0 when off."""
  def __init__(self, params):
    self.params = params
    self.scale = 0.0
    self.next_ns = 0
    self.last_ns = 0

  def sample(self, now_ns: int) -> float:
    if now_ns < self.last_ns:
      self.next_ns = 0
    self.last_ns = now_ns
    if now_ns >= self.next_ns:
      self.next_ns = now_ns + 1_000_000_000
      try:
        raw, readable = read_saved(self.params, KEY, 16)
        safe, safe_readable = read_saved(self.params, 'SafeMode', 16)
        enabled = readable and safe_readable and raw == b'1' and safe in (None, b'0')
        percent = 0.0
        if enabled:
          raw, readable = read_saved(self.params, STRENGTH_KEY, 16)
          percent = (DEFAULT_STRENGTH_PERCENT if raw is None else float(raw)) if readable else 0.0
        self.scale = percent / 100.0 if math.isfinite(percent) and MIN_STRENGTH_PERCENT <= percent <= MAX_STRENGTH_PERCENT else 0.0
      except (OSError, RuntimeError, TypeError, ValueError):
        self.scale = 0.0
    return self.scale
