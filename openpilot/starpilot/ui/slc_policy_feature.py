from openpilot.starpilot.speed_limits.runtime_settings import (
  ADVANCE_BYTES, ADVANCE_KEYS, ADVANCE_SECONDS, AUTO_OFFSET_BYTES, CONFIRMATION_BYTES, CONFIRMATION_CHOICES, LOWER_DISTANCE_BYTES,
  LOWER_MODE_BYTES, PEDAL_OVERRIDE_BYTES, PEDAL_OVERRIDE_CHOICES, PEDAL_OVERRIDE_KEY, PedalOverride, lower_timing,
)
from openpilot.starpilot.speed_limits.lower_timing import (
  AUTO_OFFSET_KEY, AUTO_OFFSETS_S, DEFAULT_AUTO_OFFSET_S, DEFAULT_LOWER_DISTANCE_M, DEFAULT_LOWER_SECONDS, FEET_TO_SAVED_M,
  LOWER_DISTANCE_KEY, LOWER_DISTANCES_M, LOWER_MODE_CHOICES, LOWER_MODE_KEY, SAVED_DISTANCES_M, LowerMode,
)
from openpilot.starpilot.ui.feature_settings_state import FeatureRow

SLC_ADVANCE_CHOICES = ('Off', *(f'{seconds} s' for seconds in ADVANCE_SECONDS[1:]))
SLC_LOWER_SECONDS_CHOICES = SLC_ADVANCE_CHOICES[1:]
LOWER_TIMING_KEYS = (LOWER_MODE_KEY, LOWER_DISTANCE_KEY, AUTO_OFFSET_KEY)
_SAVED_M_TO_FEET = {metres: feet for feet, metres in FEET_TO_SAVED_M.items()}


def distance_label(metres: int, is_metric: bool) -> str:
  if is_metric:
    return f'{metres} m'
  return f'{_SAVED_M_TO_FEET.get(metres, round(metres * 3.28084 / 10) * 10)} ft'


def distance_choices(is_metric: bool) -> tuple[int, ...]:
  """Saved metres for this unit's choices: 50-500 m, or 200-1600 ft in whole hundreds."""
  return LOWER_DISTANCES_M if is_metric else tuple(FEET_TO_SAVED_M.values())


def offset_label(seconds: int) -> str:
  return 'At the sign' if seconds == 0 else f'{seconds} s before the sign' if seconds > 0 else f'{-seconds} s after the sign'


def lower_timing_value(key: str, label: str) -> int | None:
  """The saved number for a lower-limit timing choice, in either display unit; None for anything else."""
  if key == LOWER_MODE_KEY:
    return LOWER_MODE_CHOICES.index(label) if label in LOWER_MODE_CHOICES else None
  if key == LOWER_DISTANCE_KEY:
    return next((metres for metres in SAVED_DISTANCES_M if label in (distance_label(metres, True), distance_label(metres, False))), None)
  if key == AUTO_OFFSET_KEY:
    return next((seconds for seconds in AUTO_OFFSETS_S if label == offset_label(seconds)), None)
  return None


def _lower_rows(read_value, readable, *, allowed):
  """Adopt lower limits early (Off, Seconds before, Distance before, Auto), then the chosen mode's own setting."""
  saved = {}
  for key, allowed_bytes in ((LOWER_MODE_KEY, LOWER_MODE_BYTES), (LOWER_DISTANCE_KEY, LOWER_DISTANCE_BYTES),
                             (AUTO_OFFSET_KEY, AUTO_OFFSET_BYTES), (ADVANCE_KEYS[1], ADVANCE_BYTES)):
    _, raw, readable_value = read_value(key)
    if readable_value and raw in allowed_bytes:
      saved[key] = int(raw)
  # An unusable saved mode is Off (as the runtime treats it) and offered for repair; the other values fall back to
  # their defaults as the runtime does.
  _, raw_mode, readable_mode = read_value(LOWER_MODE_KEY)
  valid = readable_mode and (raw_mode is None or LOWER_MODE_KEY in saved)
  timing = lower_timing(saved, saved.get(ADVANCE_KEYS[1], 0))
  rows = [FeatureRow(LOWER_MODE_KEY, 'Adopt lower limits early', LOWER_MODE_CHOICES[timing.mode] if valid else 'Invalid', raw_mode,
    LOWER_MODE_CHOICES if valid else ('Off',), available=allowed and readable(LOWER_MODE_KEY), default_value='Off',
    repair_value='' if valid else 'Off',
    reason=('Off waits for the sign. Seconds before and Distance before take the new limit that far ahead. '
            'Auto takes it where slowing must start to be down to the new limit at the sign') if valid else
           'Invalid saved lower-limit timing; restore Off')]
  if not valid or timing.mode is LowerMode.OFF:
    return rows
  if timing.mode is LowerMode.SECONDS:
    key, label, value = ADVANCE_KEYS[1], 'Seconds before the limit', f'{timing.seconds} s'
    choices, default = SLC_LOWER_SECONDS_CHOICES, f'{DEFAULT_LOWER_SECONDS} s'
    reason = 'Take lower mapped limits this many seconds ahead at your current speed'
  elif timing.mode is LowerMode.DISTANCE:
    metric, _, metric_valid = read_value('IsMetric')
    is_metric = metric_valid and metric == '1'
    key, label, value = LOWER_DISTANCE_KEY, 'Distance before the limit', distance_label(timing.distance_m, is_metric)
    choices = tuple(distance_label(metres, is_metric) for metres in distance_choices(is_metric))
    choices = choices if value in choices else (value, *choices)  # a distance saved in the other unit stays as it is
    default, reason = distance_label(DEFAULT_LOWER_DISTANCE_M, is_metric), 'Take lower mapped limits this far ahead on the road'
  else:
    key, label, value = AUTO_OFFSET_KEY, 'Reach the new limit', offset_label(timing.offset_s)
    choices, default = tuple(offset_label(seconds) for seconds in AUTO_OFFSETS_S), offset_label(DEFAULT_AUTO_OFFSET_S)
    reason = 'Where Auto has you down to the new limit, in seconds at the new speed'
  _, raw, _ = read_value(key)
  rows.append(FeatureRow(key, label, value, raw, choices, available=allowed and readable(key), default_value=default,
                         reason=reason if readable(key) else 'Saved value unreadable'))
  return rows


def policy_rows(read_value, readable, *, allowed):
  rows = []
  _, raw_confirmation, readable_confirmation = read_value('SLCConfirmation')
  valid_confirmation = readable_confirmation and raw_confirmation in (None, *CONFIRMATION_BYTES)
  confirmation = CONFIRMATION_CHOICES[int(raw_confirmation or b'0')] if valid_confirmation else 'Invalid'
  rows.append(FeatureRow('SLCConfirmation', 'Confirm limits', confirmation, raw_confirmation,
    tuple(CONFIRMATION_CHOICES.values()), available=allowed and readable('SLCConfirmation'), default_value='Off',
    repair_value='' if valid_confirmation else 'Both',
    reason='Off adopts limits automatically. For prompts, + accepts and − declines within 30 seconds'
      if valid_confirmation else 'Invalid saved confirmation mode; choose a confirmation policy'))
  key = ADVANCE_KEYS[0]
  advance, raw_advance, readable_advance = read_value(key)
  valid_advance = readable_advance and (raw_advance is None or raw_advance in ADVANCE_BYTES)
  rows.append(FeatureRow(key, 'Adopt higher limits early',
    SLC_ADVANCE_CHOICES[int(advance)] if valid_advance else f'Saved {advance}', raw_advance,
    SLC_ADVANCE_CHOICES if valid_advance else ('Off',), available=allowed, default_value='Off',
    reason='Offer or adopt higher mapped limits this many seconds early at the current speed'
      if valid_advance else 'Invalid saved advance time; restore Off'))
  rows.extend(_lower_rows(read_value, readable, allowed=allowed))
  _, raw_override, readable_override = read_value(PEDAL_OVERRIDE_KEY)
  resume_limit = PEDAL_OVERRIDE_CHOICES[PedalOverride.OFF]
  default_override = PEDAL_OVERRIDE_CHOICES[PedalOverride.SPEED_REACHED]
  valid_override = readable_override and (raw_override is None or raw_override in PEDAL_OVERRIDE_BYTES)
  rows.append(FeatureRow(PEDAL_OVERRIDE_KEY, 'After an accelerator override',
    default_override if raw_override is None else PEDAL_OVERRIDE_CHOICES[int(raw_override)] if valid_override else 'Invalid',
    raw_override, PEDAL_OVERRIDE_CHOICES if valid_override else (resume_limit,),
    available=allowed and readable(PEDAL_OVERRIDE_KEY), default_value=default_override,
    repair_value='' if valid_override else resume_limit,
    reason='Cruise uses this target when you lift off the accelerator. Held speed stays at or below SET.'))
  return rows
