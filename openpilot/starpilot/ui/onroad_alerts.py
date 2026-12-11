"""Source-supplied alerts with native compact lane-guidance rendering."""

from dataclasses import replace
import re

from openpilot.starpilot.ui.raylib import rl

from openpilot.system.ui.lib.multilang import tr_display as tr
from openpilot.system.ui.lib.display_translation import DisplayText

from openpilot.common.filter_simple import BounceFilter, FirstOrderFilter
from openpilot.starpilot.ui.onroad_state import AlertSize, OnroadAlert
from openpilot.selfdrive.ui.mici.onroad.alert_renderer import Alert as NativeAlert, AlertRenderer as NativeAlertRenderer
from openpilot.starpilot.ui.presentation import BitmapFonts, FontRole, Profile

# Set Following Distance to Current's table of changed points on the comma 3X screen (the comma 4 uses the whole screen).
POINT_TABLE_LARGE_HEIGHT = 520


def _wrap_display(text, measure, width):
  lines, current = [], ""
  for word in re.findall(r"\S+\s*", text):
    chunks = (word,) if measure(DisplayText(word.rstrip())) <= width else tuple(word)
    for chunk in chunks:
      candidate = current + chunk
      if current and measure(DisplayText(candidate.rstrip())) > width:
        lines.append(DisplayText(current.rstrip()))
        current = chunk.lstrip()
      else:
        current = candidate
  if current.strip():
    lines.append(DisplayText(current.rstrip()))
  return lines


class AlertRenderer:
  def __init__(self, fonts: BitmapFonts):
    self.fonts = fonts
    self._position = BounceFilter(0, 0.1, 1 / 60, initialized=fonts.profile == Profile.COMPACT)
    self._alpha = FirstOrderFilter(0, 0.05, 1 / 60)
    self._lane_renderer: NativeAlertRenderer | None = None
    self._lane_visible = False
    self._compact_layout_key = None
    self._compact_pages = [[]]
    self._page_started = 0.
    self._previous: OnroadAlert | None = None
    self.text_only_alert_names: frozenset[str] = frozenset()

  def _fit_size(self, text, role, size, width, letter_spacing=0):
    while size > 26 and self.fonts.measure(text, role, size, spacing=size * letter_spacing).width > width:
      size -= 2
    return size

  def _center(self, text: str, role: FontRole, size: int, rect: rl.Rectangle, y: float,
              color: rl.Color = rl.WHITE, *, letter_spacing: float = 0) -> None:
    text = DisplayText(tr(text))
    size = self._fit_size(text, role, size, rect.width, letter_spacing)
    spacing = size * letter_spacing
    lines = text.split('\n')
    height = self.fonts.measure(text, role, size, spacing=spacing).height
    # Preserve Raylib's measured newline spacing when drawing lines separately.
    line_step = (height - self.fonts.measure(lines[0], role, size, spacing=spacing).height) / max(1, len(lines) - 1)
    for line in lines:
      measured = self.fonts.measure(line, role, size, spacing=spacing)
      self.fonts.draw(line, role, size, rect.x + (rect.width - measured.width) / 2, y, color, spacing=spacing)
      y += line_step

  def render(self, rect: rl.Rectangle, alert: OnroadAlert, *, signal_direction: int = 0) -> None:
    event_name = alert.alert_type.split('/', 1)[0]
    text1, text2 = alert.text1, alert.text2
    if event_name == 'personalityChanged' and text1.lower().startswith('driving personality: '):
      text1, text2 = text1[len('driving personality: '):], 'Driving Personality'
    if text1 or text2:
      alert = replace(alert, text1=DisplayText(tr(text1)), text2=DisplayText(tr(text2)))
    if self.fonts.profile == Profile.COMPACT:
      lane_event = event_name in ('preLaneChangeLeft', 'preLaneChangeRight', 'laneChangeBlocked', 'laneChange',
                                                                    'steerTempUnavailable', 'steerTempUnavailableSilent')
      if lane_event or (self._lane_visible and alert.size == AlertSize.NONE):
        if self._lane_renderer is None:
          self._lane_renderer = NativeAlertRenderer()
        native = NativeAlert(alert.text1, alert.text2, size=list(AlertSize).index(alert.size),
                             status=2 if alert.critical else 1 if alert.user_prompt else 0,
                             visual_alert=alert.visual_alert, alert_type=alert.alert_type) if lane_event else None
        self._lane_visible = self._lane_renderer.render_alert(rect, native, signal_direction=signal_direction)
        self._previous = None
        self._alpha.x = 0
        return
      if self._lane_visible and self._lane_renderer is not None:
        self._lane_renderer._prev_alert = None
        self._lane_renderer._alpha_filter.x = 0
        self._lane_visible = False
    compact_y = self._position.update(rect.y - 50 if alert.size == AlertSize.NONE else rect.y) \
      if self.fonts.profile == Profile.COMPACT else rect.y
    if alert.size != AlertSize.NONE and self._previous is None:
      self._compact_layout_key = None
    if alert.size == AlertSize.NONE:
      self._alpha.update(0)
      if self._alpha.x <= .01 or self._previous is None:
        self._previous = None
        return
      alert = self._previous
    else:
      self._previous = alert
      self._alpha.update(1)
    if alert.rows:
      if self.fonts.profile == Profile.LARGE:
        self._point_table(rect, alert, self._position.update(rect.y + rect.height - POINT_TABLE_LARGE_HEIGHT),
                          POINT_TABLE_LARGE_HEIGHT)
      else:
        self._point_table(rect, alert, compact_y, rect.height)
      return
    if self.fonts.profile == Profile.LARGE:
      height = rect.height if alert.size == AlertSize.FULL else 271 if alert.size == AlertSize.SMALL else 420
      self._large(rect, alert, self._position.update(rect.y + rect.height - height),
                  text_only=alert.alert_type.split('/', 1)[0] in self.text_only_alert_names)
    else:
      self._compact(rect, alert, compact_y)

  def _point_table(self, rect: rl.Rectangle, alert: OnroadAlert, top: float, height: float) -> None:
    """Set Following Distance to Current: the personality and the time set on one line, then every changed 10 mph
    point as "30 mph  1.25 -> 1.80": one column up to four points, else two without "mph" when the top line already
    says mph, so the numbers stay large. The arrow is drawn: the bitmap fonts have no arrow glyph."""
    compact = self.fonts.profile == Profile.COMPACT
    scale = 1. if compact else 2.
    alpha = self._alpha.x
    background = rl.Color(0, 0, 0, int(255 * 0.9 * alpha))
    solid = round(height * 0.85)
    rl.draw_rectangle(int(rect.x), int(top), int(rect.width), solid, background)
    rl.draw_rectangle_gradient_v(int(rect.x), int(top + solid), int(rect.width), int(height - solid),
                                 background, rl.Color(0, 0, 0, 0))
    bright = rl.Color(255, 255, 255, int(255 * 0.95 * alpha))
    dim = rl.Color(255, 255, 255, int(255 * 0.6 * alpha))
    pad = 18 * scale
    width = rect.width - 2 * pad
    title, detail = (str(alert.text1).lower(), str(alert.text2).lower()) if compact else (str(alert.text1), str(alert.text2))
    detail_size = 26 * scale
    detail_w = self.fonts.measure(detail, FontRole.ROMAN, detail_size).width
    title_size = self._fit_size(title, FontRole.DISPLAY, 44 * scale, width - detail_w - pad, -0.02)
    title_h = self.fonts.measure(title, FontRole.DISPLAY, title_size).height
    detail_h = self.fonts.measure(detail, FontRole.ROMAN, detail_size).height
    title_y = top + 6 * scale
    self.fonts.draw(title, FontRole.DISPLAY, title_size, rect.x + pad, title_y, bright, spacing=-0.02 * title_size)
    self.fonts.draw(detail, FontRole.ROMAN, detail_size, rect.x + rect.width - pad - detail_w,
                    title_y + (title_h - detail_h) * 0.7, dim)

    rows = alert.rows
    columns = 1 if len(rows) <= 4 else 2
    per_column = -(-len(rows) // columns)
    area_top = title_y + title_h * 0.92 + 4 * scale
    line_h = (top + height - 10 * scale - area_top) / per_column
    column_gap = pad * 1.5
    column_w = (width - column_gap * (columns - 1)) / columns

    # The points are 10 mph apart in any units; the top line names mph only when the display is in mph.
    unit = "" if columns == 2 and detail.endswith("mph") else " mph"

    def widths(size):
      label = self.fonts.measure("90" + unit, FontRole.ROMAN, size).width
      value = self.fonts.measure("0.00", FontRole.BOLD, size).width
      return label, value, size * 0.8, size * 0.4

    size = min(34 * scale, line_h * 0.8)
    while size > 14 * scale and sum((widths(size)[0], 2 * widths(size)[1], widths(size)[2], 3 * widths(size)[3])) > column_w:
      size -= 1
    label_w, value_w, arrow_w, gap = widths(size)
    text_h = self.fonts.measure("0", FontRole.ROMAN, size).height
    for index, (speed, old, new) in enumerate(rows):
      column, line = divmod(index, per_column)
      x = rect.x + pad + column * (column_w + column_gap)
      y = area_top + line * line_h + (line_h - text_h) / 2
      label = f"{speed}{unit}"
      self.fonts.draw(label, FontRole.ROMAN, size, x + label_w - self.fonts.measure(label, FontRole.ROMAN, size).width, y, dim)
      x += label_w + gap
      self.fonts.draw(f"{old:.2f}", FontRole.ROMAN, size, x, y, dim)
      x += value_w + gap
      middle, thickness = y + text_h * 0.52, max(2., size * 0.09)
      tip = rl.Vector2(x + arrow_w, middle)
      rl.draw_line_ex(rl.Vector2(x, middle), tip, thickness, bright)
      rl.draw_line_ex(rl.Vector2(x + arrow_w - size * 0.3, middle - size * 0.25), tip, thickness, bright)
      rl.draw_line_ex(rl.Vector2(x + arrow_w - size * 0.3, middle + size * 0.25), tip, thickness, bright)
      x += arrow_w + gap
      self.fonts.draw(f"{new:.2f}", FontRole.BOLD, size, x, y, bright)

  def _large(self, rect: rl.Rectangle, alert: OnroadAlert, animated_y: float, *, text_only: bool = False) -> None:
    background_alpha = int(255 * 0.9 * self._alpha.x)
    title_color = rl.Color(255, 255, 255, background_alpha)
    subtitle_color = rl.Color(255, 255, 255, int(255 * 0.65 * self._alpha.x))
    if alert.size == AlertSize.FULL:
      color = (rl.Color(255, 0, 21, background_alpha) if alert.critical else
               rl.Color(255, 115, 0, background_alpha) if alert.user_prompt else rl.Color(0, 0, 0, background_alpha))
      solid = round(rect.height * 0.2)
      rl.draw_rectangle(int(rect.x), int(rect.y), int(rect.width), solid, color)
      rl.draw_rectangle_gradient_v(int(rect.x), int(rect.y + solid), int(rect.width), int(rect.height - solid),
                                   color, rl.Color(color.r, color.g, color.b, 0))
      size = self._fit_size(alert.text1, FontRole.BOLD, 100 if len(alert.text1) > 16 else 110, rect.width - 120, -0.02)
      title_h = self.fonts.measure(alert.text1, FontRole.BOLD, size, spacing=size * -0.02).height
      self._center(alert.text1, FontRole.BOLD, size, rl.Rectangle(rect.x + 60, rect.y, rect.width - 120, rect.height),
                   animated_y + (rect.height - title_h) / 2, title_color,
                   letter_spacing=-0.02)
      self._center(alert.text2, FontRole.NORMAL, 56, rl.Rectangle(rect.x + 60, rect.y, rect.width - 120, rect.height),
                   animated_y + (rect.height - title_h) / 2 + title_h,
                   subtitle_color, letter_spacing=0.025)
      return
    alert_height = 271 if alert.size == AlertSize.SMALL else 420
    y = rect.y + rect.height - alert_height
    color = rl.Color(218, 111, 37, background_alpha) if alert.user_prompt else rl.Color(0, 0, 0, background_alpha)
    title_size = self._fit_size(alert.text1, FontRole.BOLD, 60 if alert.size == AlertSize.SMALL else 88, rect.width - 120, -0.02)
    title_h = self.fonts.measure(alert.text1, FontRole.BOLD, title_size, spacing=title_size * -0.02).height
    plateau_y = round(animated_y + (alert_height - title_h) / 2) - 2
    plateau_h = round(title_h) + 4
    if not text_only:
      rl.draw_rectangle_gradient_v(int(rect.x), int(y), int(rect.width), int(plateau_y - y), rl.BLANK, color)
      rl.draw_rectangle(int(rect.x), int(plateau_y), int(rect.width), plateau_h, color)
      rl.draw_rectangle_gradient_v(int(rect.x), int(plateau_y + plateau_h), int(rect.width), int(y + alert_height - plateau_y - plateau_h),
                                   color, rl.BLANK)
    text_rect = rl.Rectangle(rect.x + 60, y, rect.width - 120, alert_height)
    title_y = animated_y + (alert_height - title_h) / 2
    if text_only:
      shadow = rl.Color(0, 0, 0, int(220 * self._alpha.x))
      self._center(alert.text1, FontRole.BOLD, title_size,
                   rl.Rectangle(text_rect.x + 3, text_rect.y, text_rect.width, text_rect.height),
                   title_y + 3, shadow, letter_spacing=-0.02)
    self._center(alert.text1, FontRole.BOLD, title_size, text_rect, title_y, title_color, letter_spacing=-0.02)
    if alert.size == AlertSize.MID:
      if text_only:
        self._center(alert.text2, FontRole.NORMAL, 56,
                     rl.Rectangle(text_rect.x + 2, text_rect.y, text_rect.width, text_rect.height),
                     title_y + title_h + 2, rl.Color(0, 0, 0, int(200 * self._alpha.x)), letter_spacing=0.025)
      self._center(alert.text2, FontRole.NORMAL, 56, text_rect, title_y + title_h,
                   subtitle_color, letter_spacing=0.025)

  def _compact(self, rect: rl.Rectangle, alert: OnroadAlert, animated_y: float) -> None:
    background_alpha = int(255 * 0.9 * self._alpha.x)
    title_color = rl.Color(255, 255, 255, background_alpha)
    subtitle_color = rl.Color(255, 255, 255, int(255 * 0.65 * self._alpha.x))
    color = (rl.Color(255, 0, 21, background_alpha) if alert.critical else
               rl.Color(255, 115, 0, background_alpha) if alert.user_prompt else rl.Color(0, 0, 0, background_alpha))
    event_name = alert.alert_type.split('/', 1)[0]
    height = rect.height
    solid_height = round(height * 0.2)
    rl.draw_rectangle(int(rect.x), int(rect.y), int(rect.width), solid_height, color)
    rl.draw_rectangle_gradient_v(int(rect.x), int(rect.y + solid_height), int(rect.width), int(height - solid_height),
                                 color, rl.Color(color.r, color.g, color.b, 0))
    text = tr(alert.text1).lower()
    subtitle = tr(alert.text2).lower()
    if event_name == 'personalityChanged' and text.startswith('driving personality: '):
      text = text.removeprefix('driving personality: ')
      subtitle = 'driving personality'
    top = 2 if alert.size == AlertSize.FULL else 18
    width, height = rect.width - 48, rect.height - top - 12
    key = text, subtitle, width, height
    if key != self._compact_layout_key:
      self._compact_pages = self._layout_rows(text, subtitle, width, height)
      self._compact_layout_key = key
      self._page_started = rl.get_time() if len(self._compact_pages) > 1 else 0.
    page = 0
    if len(self._compact_pages) > 1:
      page = int(max(0., rl.get_time() - self._page_started) / 4) % len(self._compact_pages)
    for line, role, size, spacing, y in self._compact_pages[page]:
      color = title_color if role == FontRole.DISPLAY else subtitle_color
      self.fonts.draw(line, role, size, rect.x + 24, animated_y + top + y, color, spacing=spacing)

  def _layout_rows(self, title, subtitle, width, height):
    title_size = 82 if len(title) <= 12 else 70 if len(title) <= 16 else 54
    subtitle_size = 36
    while True:
      rows = []
      bottom = 0
      for text, role, size, spacing in ((title, FontRole.DISPLAY, title_size, -0.02 * title_size),
                                        (subtitle, FontRole.ROMAN, subtitle_size, 0.025 * subtitle_size)):
        if not text:
          continue
        def measure(line, role=role, size=size, spacing=spacing):
          return self.fonts.measure(line, role, size, spacing=spacing)
        y = max(0, bottom - 4)
        for paragraph in text.split('\n'):
          lines = _wrap_display(paragraph, lambda line: measure(line).width, width) or [DisplayText('')]
          for line in lines:
            rows.append((line, role, size, spacing, y))
            bottom = y + measure(line or ' ').height
            y = bottom
      if bottom <= height:
        return [rows]
      if title_size == 12:
        # A translation longer than the entire screen still gets every line at reading size.
        pages, page, offset = [], [], 0.
        title_rows = [row for row in rows if row[1] == FontRole.DISPLAY]
        for line, role, size, spacing, y in rows:
          row_height = self.fonts.measure(line or ' ', role, size, spacing=spacing).height
          if page and y - offset + row_height > height:
            pages.append(page)
            pin = title_rows if role == FontRole.ROMAN and title_rows and rows[len(title_rows)][4] + row_height <= height else []
            page = pin.copy()
            offset = y - (rows[len(title_rows)][4] if pin else 0.)
          page.append((line, role, size, spacing, y - offset))
        return [*pages, page]
      title_size = max(12, title_size - 2)
