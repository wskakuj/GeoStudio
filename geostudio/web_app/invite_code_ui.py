"""Lightweight, segmented entry for the existing 128-bit invitation code.

The fixed GS prefix is not secret. The eight groups are held only in the
open form. No network calls, clipboard writes, image redraws or polling.
"""
from __future__ import annotations

import re
import tkinter as tk

from .auth_ui import CARD, FIELD, BORDER, INK, MUTED, LINK, BLUE, FOCUS, DISABLED

HEX = frozenset("0123456789ABCDEF")
GROUP_COUNT = 8
GROUP_LENGTH = 4


def split_code(value: str) -> tuple[str, ...] | None:
    """Accept the same full-code spelling variants as the Worker."""
    if not isinstance(value, str) or len(value) > 256:
        return None
    raw = re.sub(r"^GS-?", "", value.strip().upper())
    raw = re.sub(r"[\s-]", "", raw)
    if not re.fullmatch(r"[0-9A-F]{32}", raw):
        return None
    return tuple(raw[i:i + GROUP_LENGTH] for i in range(0, len(raw), GROUP_LENGTH))


class InviteCodeField(tk.Frame):
    """Nine native entries: a fixed prefix, and eight editable groups.

    The prefix and groups 1-4 occupy the first row; groups 5-8 continue
    directly beneath them. All editable entries are ordered for Tab.
    """
    def __init__(self, parent, theme):
        super().__init__(parent, bg=CARD, bd=0)
        self.theme = theme
        self.enabled = True
        heading = tk.Frame(self, bg=CARD)
        heading.pack(fill="x", pady=(0, theme.dp(5)))
        theme.label(heading, "Kod zaproszenia", size=10, bold=True).pack(side="left")
        self.paste_button = theme.button(
            heading, "Wklej kod", self.paste, "Link")
        self.paste_button.pack(side="right")
        self.row = tk.Frame(self, bg=CARD, bd=0)
        self.row.pack(fill="x")
        self._vars = [tk.StringVar(master=self) for _ in range(GROUP_COUNT)]
        self.entries = []
        font = ("Consolas" if theme.family == "Segoe UI" else "DejaVu Sans Mono", 11)
        common = dict(
            font=font, justify="center", bg=FIELD, fg=INK,
            readonlybackground=FIELD, disabledbackground=FIELD, disabledforeground=DISABLED,
            insertbackground=INK, selectbackground=BLUE, selectforeground="white",
            relief="flat", bd=0, highlightthickness=theme.dp(1),
            highlightbackground=BORDER, highlightcolor=FOCUS, exportselection=False,
        )
        self.prefix_entry = tk.Entry(self.row, width=3, takefocus=False, **common)
        self.prefix_entry.insert(0, "GS")
        self.prefix_entry.configure(state="readonly", fg=LINK)
        self.prefix_entry.grid(row=0, column=0, sticky="ew", ipady=theme.dp(6))
        self.prefix_entry.bind("<<Paste>>", lambda _: self._paste_event(None))
        self.prefix_entry.bind("<<PasteSelection>>", lambda _: "break")
        validate = (self.register(self._valid_group), "%P")
        for i, variable in enumerate(self._vars):
            row, slot = divmod(i, 4)
            col = 2 + slot * 2
            # Keep the second row aligned beneath the first four groups.
            theme.label(self.row, "-", size=10, fg=MUTED, wrap=0).grid(
                row=row, column=col - 1, padx=theme.dp(2))
            self.row.grid_columnconfigure(col, weight=1, uniform="invite_group")
            entry = tk.Entry(
                self.row, width=5, textvariable=variable,
                validate="key", validatecommand=validate, **common)
            self.entries.append(entry)
            entry.grid(row=row, column=col, sticky="ew",
                       pady=(theme.dp(5) if row else 0, 0), ipady=theme.dp(6))
            entry.bind("<KeyPress>", lambda event, n=i: self._key(event, n))
            entry.bind("<BackSpace>", lambda event, n=i: self._backspace(event, n))
            entry.bind("<Left>", lambda event, n=i: self._arrow(event, n, -1))
            entry.bind("<Right>", lambda event, n=i: self._arrow(event, n, 1))
            entry.bind("<<Paste>>", lambda event, n=i: self._paste_event(n))
            # The X11 primary selection must also go through validation.
            entry.bind("<<PasteSelection>>", lambda event, n=i: self._paste_selection(n))
        theme.label(
            self, "8 grup po 4 znaki. Możesz wkleić cały kod naraz.",
            size=9, fg=MUTED,
        ).pack(fill="x", pady=(theme.dp(6), 0))

    @staticmethod
    def _valid_group(value):
        return len(value) <= GROUP_LENGTH and all(ch.upper() in HEX for ch in value)

    def get(self):
        parts = [v.get().upper() for v in self._vars]
        if not all(len(part) == GROUP_LENGTH and all(ch in HEX for ch in part)
                   for part in parts):
            return ""
        return "GS-" + "-".join(parts)

    def set(self, code):
        """Populate a whole code atomically; invalid clipboard data changes nothing."""
        parts = ("",) * GROUP_COUNT if code == "" else split_code(code)
        if parts is None:
            return False
        for variable, part in zip(self._vars, parts):
            variable.set(part)
        return True

    def clear(self):
        self.set("")

    def focus(self):
        index = next((i for i, v in enumerate(self._vars)
                      if len(v.get()) != GROUP_LENGTH), 0)
        self._focus_group(index)

    def _focus_group(self, index, select=False, at_end=False):
        if not self.enabled or not 0 <= index < GROUP_COUNT:
            return
        entry = self.entries[index]
        entry.focus_set()
        entry.selection_clear()
        if select:
            entry.selection_range(0, "end")
        entry.icursor("end" if at_end or select else 0)

    def set_enabled(self, enabled):
        self.enabled = bool(enabled)
        state = "normal" if enabled else "disabled"
        for entry in self.entries:
            if str(entry.cget("state")) != state:
                entry.configure(state=state)
        self.prefix_entry.configure(state="readonly" if enabled else "disabled")
        self.paste_button.configure(state=state)

    def _key(self, event, index):
        # Let native Tk handle shortcuts, Tab, selection, Delete and Return.
        if not self.enabled or event.state & (0x4 | 0x8):
            return None
        char = event.char
        if not char or not char.isprintable():
            return None
        entry = self.entries[index]
        if char in "- ":
            if len(entry.get()) == GROUP_LENGTH:
                self._focus_group(index + 1, select=True)
            return "break"
        char = char.upper()
        if len(char) != 1 or char not in HEX:
            return "break"
        old = entry.get()
        if entry.selection_present():
            start, end = entry.index("sel.first"), entry.index("sel.last")
        else:
            start = end = entry.index("insert")
        value = old[:start] + char + old[end:]
        if len(value) > GROUP_LENGTH:
            # Do not silently overwrite a previously entered digit.
            return "break"
        self._vars[index].set(value)
        entry.selection_clear()
        entry.icursor(start + 1)
        if len(value) == GROUP_LENGTH and start + 1 == GROUP_LENGTH:
            self._focus_group(index + 1, select=True)
        return "break"

    def _backspace(self, event, index):
        entry = self.entries[index]
        if (self.enabled and index > 0 and not event.state & (0x1 | 0x4 | 0x8)
                and not entry.selection_present() and entry.index("insert") == 0):
            previous = self.entries[index - 1]
            self._vars[index - 1].set(previous.get()[:-1])
            self._focus_group(index - 1, at_end=True)
            return "break"
        return None

    def _arrow(self, event, index, direction):
        if not self.enabled or event.state & (0x1 | 0x4 | 0x8):
            return None
        entry = self.entries[index]
        if entry.selection_present():
            return None
        if direction == -1 and index > 0 and entry.index("insert") == 0:
            self._focus_group(index - 1, at_end=True)
            return "break"
        if direction == 1 and index < GROUP_COUNT - 1 and entry.index("insert") == len(entry.get()):
            self._focus_group(index + 1)
            return "break"
        return None

    def _apply_paste(self, text, index=None):
        if not self.enabled:
            return False
        parts = split_code(text)
        if parts is not None:
            self.set("GS-" + "-".join(parts))
            self._focus_group(GROUP_COUNT - 1, at_end=True)
            return True
        # A copied single group can replace the selected group. Never
        # truncate an overlong or malformed code to make it look valid.
        part = text.strip().upper()
        if index is not None and 1 <= len(part) <= GROUP_LENGTH and all(ch in HEX for ch in part):
            self._vars[index].set(part)
            self._focus_group(index + 1 if len(part) == GROUP_LENGTH and index < GROUP_COUNT - 1
                              else index, at_end=True)
            return True
        self.bell()
        return False

    def paste(self, index=None):
        if not self.enabled:
            return False
        try:
            text = self.clipboard_get()
        except tk.TclError:
            self.bell()
            return False
        return self._apply_paste(text, index)

    def _paste_event(self, index):
        self.paste(index)
        return "break"

    def _paste_selection(self, index):
        if self.enabled:
            try:
                self._apply_paste(self.selection_get(selection="PRIMARY"), index)
            except tk.TclError:
                pass
        return "break"
