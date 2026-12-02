"""flipkit on-screen keyboard (X11, GTK3 + cairo).

Design:
  * Keys are physical key positions (evdev codes). Pressing one sends that key
    through XTest, so the app with focus sees a normal key press and XKB
    applies your current layout. Persian, dead keys, Ctrl+C etc. all just work.
  * Key labels are read from the live keymap for the active layout group and
    shift/caps state, so they always match what will be typed.
  * The window is a docked panel at the bottom of the screen. It never takes
    keyboard focus and reserves its space (_NET_WM_STRUT_PARTIAL), so
    maximized windows end above it instead of under it.
  * Modifiers are sticky: tap once = next key only, tap twice = locked,
    tap again = off. Nothing is ever left held down: modifiers are pressed and
    released around each key.
  * Multi-touch: every finger is tracked separately, so fast two-thumb typing
    works. Held keys repeat (backspace, arrows, letters...).
"""

import math
import subprocess

import cairo

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("GdkX11", "3.0")
gi.require_version("PangoCairo", "1.0")
from gi.repository import Gdk, GdkX11, GLib, Gtk, Pango, PangoCairo  # noqa: E402,F401

from .xkeys import XKeys  # noqa: E402

# ------------------------------------------------------------------ layout --
# (kind, evdev code / modifier name, relative width, fixed label, repeats)

def _k(code, w=1.0, label=None, repeat=True):
    return ("key", code, w, label, repeat)


def _m(name, w):
    return ("mod", name, w, MOD_LABELS[name], False)


def _col(w, top, bottom):
    """Two half-height keys stacked in one column (None leaves a half empty)."""
    return ("col", None, w, (top, bottom), False)


MOD_CODES = {"shift": 42, "ctrl": 29, "alt": 56, "super": 125}   # evdev
MOD_LABELS = {"shift": "@shift", "ctrl": "Ctrl", "alt": "Alt", "super": "Super"}
NO_REPEAT = {1, 15, 28, 58}                                        # Esc Tab Enter Caps

TOOLBAR = ([_k(1, 1.25, "Esc", False)]
           + [_k(c, 1, f"F{i}", False)
              for i, c in enumerate((59, 60, 61, 62, 63, 64, 65, 66, 67, 68, 87, 88), 1)]
           + [("gap", None, 0.5, None, False),
              _k(102, 1.1, "Home"), _k(107, 1.1, "End"),
              _k(104, 1.1, "PgUp"), _k(109, 1.1, "PgDn"), _k(111, 1.1, "Del"),
              _k(99, 1.25, "PrtSc", False),
              ("gap", None, 0.5, None, False),
              ("hide", None, 1.6, "@hide", False)])

TOOL_IDS = {id(s) for s in TOOLBAR}

ROWS = [
    [_k(41)] + [_k(c) for c in range(2, 14)] + [_k(14, 2, "@backspace")],
    [_k(15, 1.5, "@tab", False)] + [_k(c) for c in range(16, 28)] + [_k(43, 1.5)],
    [_k(58, 1.75, "@caps", False)] + [_k(c) for c in range(30, 41)] + [_k(28, 2.25, "@enter", False)],
    [_m("shift", 2.25)] + [_k(c) for c in range(44, 54)] + [_m("shift", 2.75)],
    # Arrows as on a laptop: half-height keys, Up stacked over Down between Left and Right.
    [_m("ctrl", 1.5), _m("super", 1.25), ("lang", None, 1.25, None, False), _m("alt", 1.25),
     _k(57, 6.75, ""), _col(1, None, _k(105, 1, "@left")), _col(1, _k(103, 1, "@up"), _k(108, 1, "@down")),
     _col(1, None, _k(106, 1, "@right"))],
]

LAYOUT_SHORT = {"us": "EN", "gb": "EN", "ir": "FA", "ara": "AR", "de": "DE", "fr": "FR"}
LAYOUT_NAME = {"us": "English", "gb": "English (UK)", "ir": "فارسی", "ara": "العربية",
               "de": "Deutsch", "fr": "Français"}

# ------------------------------------------------------------------ colours --
# Dark card, keys with a little depth, one blue accent.
CARD = (0.063, 0.071, 0.090, 0.95)
CARD_SOLID = (0.063, 0.071, 0.090)          # without a compositor
KEY = ((0.215, 0.235, 0.278), (0.180, 0.196, 0.235))         # gradient top, bottom
FUNC = ((0.137, 0.149, 0.180), (0.114, 0.125, 0.153))
TOOL = ((0.106, 0.118, 0.145), (0.106, 0.118, 0.145))
ACCENT = ((0.196, 0.627, 1.0), (0.106, 0.494, 0.902))        # active / pressed
ACCENT_SOFT = ((0.149, 0.243, 0.373), (0.125, 0.208, 0.322)) # one-shot modifier
ENTER = ((0.153, 0.400, 0.682), (0.122, 0.333, 0.588))
TEXT = (0.95, 0.96, 0.98)
SUBTEXT = (0.53, 0.58, 0.66)
TOOLTEXT = (0.68, 0.72, 0.79)
FLASH_MS = 110

INVISIBLE = {"\u200c": "ZWNJ", "\u200d": "ZWJ", "\u200e": "LRM", "\u200f": "RLM",
             "\u00a0": "NBSP", "\u202f": "NNBSP"}

REPEAT_DELAY_MS, REPEAT_INTERVAL_MS = 450, 45


def log(msg):
    print(msg, flush=True)


def layout_codes():
    """['us', 'ir'] from the X server's current XKB config."""
    try:
        out = subprocess.run(["setxkbmap", "-query"], capture_output=True, text=True,
                             timeout=2).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    for line in out.splitlines():
        if line.startswith("layout:"):
            return [c.strip() for c in line.split(":", 1)[1].split(",") if c.strip()]
    return []


def keyval_text(kv):
    if not kv:
        return ""
    u = Gdk.keyval_to_unicode(kv)
    if u:
        ch = chr(u)
        if ch in INVISIBLE:
            return INVISIBLE[ch]
        if ch.isprintable() and not ch.isspace():
            return ch
    name = Gdk.keyval_name(kv) or ""
    return name.replace("dead_", "◌").replace("_", " ")


def rounded_rect(cr, x, y, w, h, r):
    cr.new_sub_path()
    cr.arc(x + w - r, y + r, r, -math.pi / 2, 0)
    cr.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
    cr.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
    cr.arc(x + r, y + r, r, math.pi, 3 * math.pi / 2)
    cr.close_path()


class Keyboard:
    """Public API used by the bubble: visible(), show(), hide(), toggle()."""

    def __init__(self, on_change=None, reserve_space=True):
        self.on_change = on_change
        self.reserve_space = reserve_space
        self.error = None
        try:
            self.x = XKeys()
        except OSError as e:
            self.x, self.error = None, f"on-screen keyboard unavailable: {e}"
            log(self.error)
        self.mods = {name: 0 for name in MOD_CODES}      # 0 off, 1 next key, 2 locked
        self.pressed = {}                                # touch sequence -> key spec
        self.flash = {}                                  # id(spec) -> GLib source (tap feedback)
        self.repeat = None                               # (sequence, GLib source id)
        self.rects = []                                  # [(x, y, w, h, spec)]
        self.layouts = layout_codes()
        self.group = 0
        self.poll_src = 0
        self.geom = None
        self.keymap = Gdk.Keymap.get_default()
        self.keymap.connect("keys-changed", self._keys_changed)
        self.keymap.connect("state-changed", lambda *_: self.da.queue_draw())
        self.win = self._build()
        Gdk.Screen.get_default().connect("size-changed", self._screen_changed)

    # ------------------------------------------------------------ window --
    def _build(self):
        w = Gtk.Window(type=Gtk.WindowType.TOPLEVEL)
        w.set_title("flipkit keyboard")
        w.set_type_hint(Gdk.WindowTypeHint.DOCK)       # panel: no decorations, all desktops
        w.set_decorated(False)
        w.set_accept_focus(False)                      # typing must go to the app, not us
        w.set_focus_on_map(False)
        w.set_keep_above(True)
        w.set_skip_taskbar_hint(True)
        w.set_skip_pager_hint(True)
        w.stick()
        w.set_app_paintable(True)
        screen = w.get_screen()
        visual = screen.get_rgba_visual()
        self.alpha = bool(visual and screen.is_composited())
        if self.alpha:                                 # translucent card + shadow (picom)
            w.set_visual(visual)
        self.da = Gtk.DrawingArea()
        self.da.add_events(Gdk.EventMask.TOUCH_MASK | Gdk.EventMask.BUTTON_PRESS_MASK
                           | Gdk.EventMask.BUTTON_RELEASE_MASK)
        self.da.connect("draw", self._draw)
        self.da.connect("touch-event", self._touch)
        self.da.connect("button-press-event", self._button)
        self.da.connect("button-release-event", self._button)
        w.add(self.da)
        w.connect("realize", lambda *_: self._apply_strut())
        return w

    def _monitor(self):
        d = Gdk.Display.get_default()
        return (d.get_primary_monitor() or d.get_monitor(0)).get_geometry()

    def _place(self):
        g = self._monitor()
        W, H = g.width, g.height
        key_h = max(44, min(W / 15 * 0.88, H * 0.058))
        margin = round(H * 0.012) + 6                   # card to screen edges
        pad = round(key_h * 0.2)                        # card to keys
        unit = min((W - 2 * margin - 2 * pad) / 15, key_h * 1.28)
        gap = max(5, round(unit * 0.085))
        tb_h = round(key_h * 0.6)
        card_w = unit * 15 + 2 * pad
        card_h = 2 * pad + tb_h + 5 * key_h + 5 * gap
        top = 18                                        # room for the shadow
        height = int(top + card_h + margin)
        self.metrics = dict(unit=unit, key_h=key_h, gap=gap, tb_h=tb_h, pad=pad,
                            card=((W - card_w) / 2, top, card_w, card_h), margin=margin)
        self.geom = (g.x, g.y + g.height - height, W, height)
        self.win.set_size_request(W, height)
        self.win.resize(W, height)
        self.win.move(g.x, g.y + g.height - height)
        self._layout()
        self._apply_strut()

    def _layout(self):
        m = self.metrics
        unit, key_h, gap, pad = m["unit"], m["key_h"], m["gap"], m["pad"]
        cx, cy, _cw, _ch = m["card"]
        self.rects = []
        y = cy + pad
        for row, h in [(TOOLBAR, m["tb_h"])] + [(r, key_h) for r in ROWS]:
            scale = 15 / sum(spec[2] for spec in row)
            x = cx + pad
            for spec in row:
                w = spec[2] * scale * unit
                if spec[0] == "col":
                    hh = (h - gap / 2) / 2
                    for i, sub in enumerate(spec[3]):
                        if sub is not None:
                            self.rects.append((x + gap / 2, y + i * (hh + gap / 2), w - gap, hh, sub))
                elif spec[0] != "gap":
                    self.rects.append((x + gap / 2, y, w - gap, h, spec))
                x += w
            y += h + gap

    def _apply_strut(self):
        gw = self.win.get_window()
        if not (gw and self.geom):
            return
        cx, cy, cw, ch = self.metrics["card"]
        # only the card takes input; the transparent margins pass clicks through
        gw.input_shape_combine_region(
            cairo.Region(cairo.RectangleInt(int(cx), int(cy), int(cw), int(ch))), 0, 0)
        if not (self.x and self.reserve_space):
            return
        gx, gy, W, h = self.geom
        root_h = Gdk.Screen.get_default().get_height()
        reserved = int(ch + self.metrics["margin"])
        self.x.set_bottom_strut(gw.get_xid(), root_h - (gy + h) + reserved, gx, gx + W - 1)

    def _screen_changed(self, *_):
        if self.visible():
            GLib.timeout_add(300, lambda: (self._place(), False)[1])   # after xrandr settles

    # ------------------------------------------------------------ public --
    def visible(self):
        return self.win.get_visible()

    def show(self):
        if not self.x:
            return False
        self.layouts = layout_codes()
        self._place()
        self.win.show_all()
        self._sync_group()
        if not self.poll_src:
            self.poll_src = GLib.timeout_add(400, self._sync_group)
        self._changed()
        return True

    def hide(self):
        if not self.visible():
            return True
        self._stop_repeat()
        self.pressed.clear()
        for name in self.mods:
            self.mods[name] = 0
        self.win.hide()
        if self.poll_src:
            GLib.source_remove(self.poll_src)
            self.poll_src = 0
        self._changed()
        return True

    def toggle(self):
        return self.hide() if self.visible() else self.show()

    def _changed(self):
        if self.on_change:
            self.on_change(self.visible())

    # ------------------------------------------------------------ keymap --
    def _keys_changed(self, *_):
        self.layouts = layout_codes()
        self.da.queue_draw()

    def _n_groups(self):
        ok, keys, _vals = self.keymap.get_entries_for_keycode(38)    # the A key
        n = max((k.group for k in keys), default=0) + 1 if ok else 1
        return max(n, len(self.layouts), 1)

    def _sync_group(self):
        if self.x:
            g = self.x.group()
            if g != self.group:
                self.group = g
                self.da.queue_draw()
        return True

    def _levels(self, code):
        ok, keys, vals = self.keymap.get_entries_for_keycode(code + 8)
        if not ok:
            return None, None
        lv = {}
        for group in (self.group, 0):                 # fall back to group 0
            for k, v in zip(keys, vals):
                if k.group == group and k.level not in lv:
                    lv[k.level] = v
            if lv:
                break
        return lv.get(0), lv.get(1)

    def _label(self, code):
        """(main, corner) labels for a character key in the current state."""
        base, shifted = self._levels(code)
        shift = self.mods["shift"] > 0
        if base and shifted and Gdk.keyval_to_upper(base) == shifted and base != shifted:
            caps = self.keymap.get_caps_lock_state()
            return keyval_text(shifted if shift != caps else base), ""
        if shift:
            return keyval_text(shifted or base), ""
        corner = keyval_text(shifted) if shifted and shifted != base else ""
        return keyval_text(base), corner

    def _layout_code(self):
        return self.layouts[self.group] if self.group < len(self.layouts) else f"L{self.group + 1}"

    # ------------------------------------------------------------ input --
    def _hit(self, x, y):
        for rx, ry, w, h, spec in self.rects:
            if rx - 3 <= x <= rx + w + 3 and ry - 3 <= y <= ry + h + 3:
                return spec
        return None

    def _touch(self, _w, ev):
        seq = ev.get_event_sequence()
        if ev.type == Gdk.EventType.TOUCH_BEGIN:
            self._down(seq, ev.x, ev.y)
        elif ev.type in (Gdk.EventType.TOUCH_END, Gdk.EventType.TOUCH_CANCEL):
            self._up(seq)
        return True

    def _button(self, _w, ev):
        if ev.button != 1:
            return True
        if ev.type == Gdk.EventType.BUTTON_PRESS:
            self._down("mouse", ev.x, ev.y)
        elif ev.type == Gdk.EventType.BUTTON_RELEASE:
            self._up("mouse")
        return True

    def _down(self, seq, x, y):
        spec = self._hit(x, y)
        if not spec:
            return
        self.pressed[seq] = spec
        kind = spec[0]
        if kind == "mod":
            name = spec[1]
            self.mods[name] = (self.mods[name] + 1) % 3
        elif kind == "lang":
            n = self._n_groups()
            if n > 1 and self.x:
                self.group = (self.group + 1) % n
                self.x.lock_group(self.group)
        elif kind == "hide":
            self.pressed.pop(seq, None)
            GLib.idle_add(lambda: (self.hide(), False)[1])
            return
        elif kind == "key":
            self._send(spec[1])
            if spec[4] and spec[1] not in NO_REPEAT:
                self._stop_repeat()
                src = GLib.timeout_add(REPEAT_DELAY_MS, self._repeat_start, seq, spec[1])
                self.repeat = (seq, src)
        self.da.queue_draw()

    def _up(self, seq):
        spec = self.pressed.pop(seq, None)
        if spec is not None:                       # keep quick taps visible briefly
            k = id(spec)
            if k in self.flash:
                GLib.source_remove(self.flash[k])
            self.flash[k] = GLib.timeout_add(FLASH_MS, self._unflash, k)
        if self.repeat and self.repeat[0] == seq:
            self._stop_repeat()
        if spec and spec[0] == "key" and not any(s[0] == "key" for s in self.pressed.values()):
            for name, st in self.mods.items():          # one-shot modifiers are used up
                if st == 1:
                    self.mods[name] = 0
        self.da.queue_draw()

    def _unflash(self, k):
        self.flash.pop(k, None)
        self.da.queue_draw()
        return False

    def _send(self, code):
        if not self.x:
            return
        held = [MOD_CODES[n] + 8 for n, st in self.mods.items() if st]
        self.x.tap(code + 8, held)

    def _repeat_start(self, seq, code):
        src = GLib.timeout_add(REPEAT_INTERVAL_MS, self._repeat_tick, code)
        self.repeat = (seq, src)
        self._send(code)
        return False

    def _repeat_tick(self, code):
        self._send(code)
        return True

    def _stop_repeat(self):
        if self.repeat:
            GLib.source_remove(self.repeat[1])
            self.repeat = None

    # ------------------------------------------------------------ drawing --
    def _text(self, cr, text, x, y, w, h, size, colour, weight="Medium", align="center"):
        layout = PangoCairo.create_layout(cr)
        fd = Pango.FontDescription.from_string(f"Noto Sans {weight}")
        fd.set_absolute_size(size * Pango.SCALE)
        layout.set_font_description(fd)
        layout.set_text(text, -1)
        _ink, logical = layout.get_pixel_extents()
        limit = w * (0.45 if align == "corner" else 0.86)
        if logical.width > limit:                       # shrink long labels to fit
            fd.set_absolute_size(size * limit / logical.width * Pango.SCALE)
            layout.set_font_description(fd)
            _ink, logical = layout.get_pixel_extents()
        if align == "corner":
            tx, ty = x + w - logical.width - size * 0.55, y + size * 0.3
        else:
            tx, ty = x + (w - logical.width) / 2, y + (h - logical.height) / 2
        cr.set_source_rgb(*colour)
        cr.move_to(tx, ty)
        PangoCairo.show_layout(cr, layout)

    # --- vector icons (centred on cx, cy; s = icon size) ---
    @staticmethod
    def _icon(cr, name, cx, cy, s, colour, filled=False):
        cr.save()
        cr.set_source_rgb(*colour)
        cr.set_line_width(max(1.6, s * 0.09))
        cr.set_line_cap(cairo.LINE_CAP_ROUND)
        cr.set_line_join(cairo.LINE_JOIN_ROUND)
        h = s / 2
        if name in ("shift", "caps"):
            top = cy - h * (1.0 if name == "shift" else 1.15)
            pts = [(cx, top), (cx + h, top + h), (cx + h * 0.45, top + h),
                   (cx + h * 0.45, top + h * 1.85), (cx - h * 0.45, top + h * 1.85),
                   (cx - h * 0.45, top + h), (cx - h, top + h)]
            cr.move_to(*pts[0])
            for p in pts[1:]:
                cr.line_to(*p)
            cr.close_path()
            cr.fill() if filled else cr.stroke()
            if name == "caps":
                cr.move_to(cx - h * 0.45, top + h * 2.25)
                cr.line_to(cx + h * 0.45, top + h * 2.25)
                cr.stroke()
        elif name == "backspace":
            l, r, t, b = cx - h * 1.25, cx + h * 1.1, cy - h * 0.8, cy + h * 0.8
            cr.move_to(l, cy)
            cr.line_to(l + h * 0.75, t)
            cr.line_to(r, t)
            cr.line_to(r, b)
            cr.line_to(l + h * 0.75, b)
            cr.close_path()
            cr.stroke()
            mx, d = cx + h * 0.2, h * 0.32
            cr.move_to(mx - d, cy - d); cr.line_to(mx + d, cy + d)
            cr.move_to(mx + d, cy - d); cr.line_to(mx - d, cy + d)
            cr.stroke()
        elif name == "enter":
            r = cx + h * 1.0
            cr.move_to(r, cy - h * 0.9)
            cr.line_to(r, cy + h * 0.2)
            cr.line_to(cx - h * 1.1, cy + h * 0.2)
            cr.stroke()
            a = h * 0.5
            cr.move_to(cx - h * 1.1 + a, cy + h * 0.2 - a)
            cr.line_to(cx - h * 1.1, cy + h * 0.2)
            cr.line_to(cx - h * 1.1 + a, cy + h * 0.2 + a)
            cr.stroke()
        elif name == "tab":
            cr.move_to(cx - h * 1.1, cy); cr.line_to(cx + h * 0.9, cy)
            cr.move_to(cx + h * 0.4, cy - h * 0.5); cr.line_to(cx + h * 0.9, cy)
            cr.line_to(cx + h * 0.4, cy + h * 0.5)
            cr.move_to(cx + h * 1.15, cy - h * 0.6); cr.line_to(cx + h * 1.15, cy + h * 0.6)
            cr.stroke()
        elif name in ("left", "right", "up", "down", "hide"):
            d = {"left": (-1, 0), "right": (1, 0), "up": (0, -1), "down": (0, 1),
                 "hide": (0, 1)}[name]
            k = h * (0.55 if name != "hide" else 0.7)
            px, py = -d[1], d[0]                         # perpendicular
            tip = (cx + d[0] * k * 0.5, cy + d[1] * k * 0.5)
            cr.move_to(tip[0] - d[0] * k + px * k, tip[1] - d[1] * k + py * k)
            cr.line_to(*tip)
            cr.line_to(tip[0] - d[0] * k - px * k, tip[1] - d[1] * k - py * k)
            cr.stroke()
        elif name == "globe":
            cr.set_line_width(max(1.2, s * 0.07))
            cr.arc(cx, cy, h, 0, 2 * math.pi)
            cr.stroke()
            cr.save()
            cr.translate(cx, cy)
            cr.scale(0.45, 1)
            cr.arc(0, 0, h, 0, 2 * math.pi)
            cr.restore()
            cr.stroke()
            cr.move_to(cx - h, cy); cr.line_to(cx + h, cy)
            cr.stroke()
        cr.restore()

    @staticmethod
    def _gradient(cr, y, h, pair):
        g = cairo.LinearGradient(0, y, 0, y + h)
        g.add_color_stop_rgb(0, *pair[0])
        g.add_color_stop_rgb(1, *pair[1])
        return g

    def _key(self, cr, x, y, w, h, r, pair, pressed, flat=False):
        if pressed:
            y += 2
        elif not flat:                                   # bottom edge: depth
            rounded_rect(cr, x, y + 2, w, h, r)
            cr.set_source_rgba(0, 0, 0, 0.45)
            cr.fill()
        rounded_rect(cr, x, y, w, h, r)
        cr.set_source(self._gradient(cr, y, h, pair))
        cr.fill_preserve()
        cr.set_source_rgba(1, 1, 1, 0.10 if pressed else 0.045)   # hairline
        cr.set_line_width(1)
        cr.stroke()
        return y

    def _draw(self, _w, cr):
        if self.alpha:
            cr.set_operator(cairo.OPERATOR_SOURCE)
            cr.set_source_rgba(0, 0, 0, 0)
            cr.paint()
            cr.set_operator(cairo.OPERATOR_OVER)
        else:
            cr.set_source_rgb(*CARD_SOLID)
            cr.paint()
        if not self.rects:
            return True
        m = self.metrics
        cx, cy, cw, ch = m["card"]
        card_r = m["pad"] * 1.4
        if self.alpha:                                   # soft shadow
            for i in range(12, 0, -1):
                rounded_rect(cr, cx - i, cy - i * 0.8, cw + 2 * i, ch + 2 * i, card_r + i)
                cr.set_source_rgba(0, 0, 0, 0.022)
                cr.fill()
        rounded_rect(cr, cx, cy, cw, ch, card_r)
        cr.set_source_rgba(*CARD)
        cr.fill_preserve()
        cr.set_source_rgba(1, 1, 1, 0.06)
        cr.set_line_width(1)
        cr.stroke()

        radius = max(5, m["key_h"] * 0.16)
        active = {id(s) for s in self.pressed.values()} | set(self.flash)
        caps = self.keymap.get_caps_lock_state()
        for x, y, w, h, spec in self.rects:
            kind, value, _width, fixed, _rep = spec
            tool = id(spec) in TOOL_IDS
            half = not tool and h < m["key_h"] * 0.8
            pressed = id(spec) in active
            lit = 0
            if kind == "mod":
                lit = self.mods[value]
            elif kind == "key" and value == 58 and caps:
                lit = 2
            if pressed or lit == 2:
                pair = ACCENT
            elif lit == 1:
                pair = ACCENT_SOFT
            elif tool:
                pair = TOOL
            elif kind == "key" and value == 28:
                pair = ENTER
            elif kind == "key" and fixed is None or (kind == "key" and value == 57):
                pair = KEY
            else:
                pair = FUNC
            y = self._key(cr, x, y, w, h, radius, pair, pressed, flat=tool)
            fg = TEXT if (pair is not TOOL or pressed) else TOOLTEXT
            mid_x, mid_y = x + w / 2, y + h / 2

            if kind == "key" and fixed is None:
                main, corner = self._label(value)
                self._text(cr, main, x, y + (h * 0.08 if corner and len(main) > 1 else 0), w, h,
                           h * (0.38 if len(main) <= 1 else 0.2), fg)
                if corner:
                    self._text(cr, corner, x, y, w, h, h * 0.2,
                               TEXT if pressed else SUBTEXT, align="corner")
            elif kind == "key" and value == 57:          # space: layout name
                code = self._layout_code()
                self._text(cr, LAYOUT_NAME.get(code, code), x, y, w, h, h * 0.22,
                           TEXT if pressed else SUBTEXT, weight="Regular")
            elif kind == "lang":
                code = self._layout_code()
                s_ = h * 0.26
                self._icon(cr, "globe", mid_x - s_ * 1.05, mid_y, s_, SUBTEXT if not pressed else TEXT)
                self._text(cr, LAYOUT_SHORT.get(code, code[:2].upper()),
                           mid_x - s_ * 0.3, y, s_ * 2.6, h, h * 0.27, fg, weight="SemiBold")
            elif fixed and fixed.startswith("@"):
                name = fixed[1:]
                size = h * (0.42 if name in ("shift", "caps") else 0.5 if tool else 0.6 if half else 0.36)
                self._icon(cr, name, mid_x, mid_y, size, fg, filled=lit == 2)
            else:
                self._text(cr, fixed, x, y, w, h, h * (0.34 if tool else 0.25), fg,
                           weight="Medium" if tool else "SemiBold")
            if lit == 2 and kind == "mod" and value != "shift":   # locked: bar
                cr.set_source_rgba(1, 1, 1, 0.9)
                rounded_rect(cr, mid_x - 9, y + h - 8, 18, 3, 1.5)
                cr.fill()
        return True

    # ------------------------------------------------------------ tests --
    def key_center(self, code=None, kind="key"):
        """Root coordinates of a key's centre (tests)."""
        ox, oy = self.win.get_window().get_origin()[1:]
        for x, y, w, h, spec in self.rects:
            if spec[0] == kind and (code is None or spec[1] == code):
                return ox + x + w / 2, oy + y + h / 2
        raise KeyError(code)
