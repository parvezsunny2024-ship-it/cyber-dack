"""NEXUS_OS — a floating, live Windows process dashboard.

Install and run:
    py -m pip install -r requirements-monitor.txt
    py cyber_monitor.py
"""

from __future__ import annotations

import math
import multiprocessing as mp
import queue
import os
import threading
import time
import tkinter as tk
from collections import deque
from tkinter import messagebox, ttk

import psutil


# Dark-dashboard palette: cyan/mint/amber are telemetry accents, never a purple theme.
BG = "#071016"
BLACK = "#04090d"
HEADER = "#0b171f"
PANEL = "#0c1a22"
PANEL_ALT = "#10242e"
GRID = "#16323d"
BORDER = "#2b5661"
CYAN = "#48d9ea"
CYAN_DIM = "#237888"
MINT = "#53e5a3"
AMBER = "#ffbf54"
RED = "#ef6578"
TEXT = "#d7edf2"
MUTED = "#7897a1"
FONT = "Consolas"


def bytes_text(value: float) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return "0 B"


def short_text(value: str, limit: int) -> str:
    return value if len(value) <= limit else f"{value[:limit - 1]}…"


def scan_processes(out) -> None:
    static: dict = {}
    while True:
        started, rows = time.monotonic(), []
        for process in psutil.process_iter():
            try:
                with process.oneshot():
                    key = (process.pid, process.create_time())
                    if key not in static:
                        try:
                            exe = process.exe()
                        except psutil.Error:
                            exe = ""
                        try:
                            owner = short_text(process.username().split("\\")[-1], 10)
                        except psutil.Error:
                            owner = "N/A"
                        static[key] = (os.path.basename(exe) or process.name(), exe, owner)
                    name, exe, owner = static[key]
                    if not name.lower().endswith(".exe"):
                        continue
                    rows.append({"pid": process.pid, "name": name, "exe": exe or name, "owner": owner,
                                 "rss": process.memory_info().rss, "threads": process.num_threads(),
                                 "cpu": process.cpu_percent() / (psutil.cpu_count() or 1),
                                 "status": process.status().upper()})
            except psutil.Error:
                continue
        rows.sort(key=lambda row: (row["rss"], row["cpu"]), reverse=True)
        out.put(("procs", rows))
        time.sleep(max(0.5, 2.0 - (time.monotonic() - started)))


def sample_system(out) -> None:
    threading.Thread(target=scan_processes, args=(out,), daemon=True).start()
    psutil.cpu_percent(percpu=True)
    last, then = psutil.net_io_counters(), time.monotonic()
    while True:
        time.sleep(0.5)
        cores = psutil.cpu_percent(percpu=True)
        net, now = psutil.net_io_counters(), time.monotonic()
        down = max(0, net.bytes_recv - last.bytes_recv) / (now - then)
        up = max(0, net.bytes_sent - last.bytes_sent) / (now - then)
        last, then = net, now
        out.put(("fast", (cores, psutil.virtual_memory(), down, up)))


class StatTile(tk.Canvas):
    """Compact top-strip status card matching the dashboard visual language."""

    def __init__(self, master: tk.Misc, title: str, accent: str, width: int = 135) -> None:
        super().__init__(master, width=width, height=62, bg=BG, highlightthickness=0)
        self.title, self.accent, self.main, self.detail, self.percent = title, accent, "--", "", 0.0
        self.redraw()

    def set(self, main: str, detail: str = "", percent: float = 0.0) -> None:
        self.main, self.detail = main, detail
        self.percent = max(0.0, min(100.0, percent))
        self.redraw()

    def redraw(self) -> None:
        self.delete("all")
        width = max(self.winfo_width(), 135)
        self.create_rectangle(1, 1, width - 2, 61, fill=PANEL, outline=GRID)
        self.create_text(8, 11, text=self.title, anchor="w", fill=MUTED, font=(FONT, 7, "bold"))
        self.create_text(8, 29, text=short_text(self.main, 19), anchor="w", fill=TEXT,
                         font=(FONT, 10, "bold"))
        self.create_text(8, 43, text=short_text(self.detail, 21), anchor="w", fill=self.accent,
                         font=(FONT, 7, "bold"))
        segments = 15
        active = int(segments * self.percent / 100)
        for index in range(segments):
            x = 8 + index * ((width - 17) / segments)
            colour = self.accent if index < active else "#153039"
            self.create_rectangle(x, 53, x + 4, 58, fill=colour, outline="")


class LineGraph(tk.Canvas):
    """Live cyan/amber graph used for the small system-rate cards."""

    def __init__(self, master: tk.Misc, title: str, width: int = 165, height: int = 62) -> None:
        super().__init__(master, width=width, height=height, bg=BG, highlightthickness=0)
        self.title = title
        self.primary: deque[float] = deque([0.0] * 26, maxlen=26)
        self.secondary: deque[float] = deque([0.0] * 26, maxlen=26)
        self.redraw()

    def set_values(self, primary: deque[float], secondary: deque[float] | None = None) -> None:
        self.primary = deque(primary, maxlen=26)
        self.secondary = deque(secondary or [], maxlen=26)
        self.redraw()

    def redraw(self) -> None:
        self.delete("all")
        width = max(self.winfo_width(), 165)
        self.create_rectangle(1, 1, width - 2, 61, fill=PANEL, outline=GRID)
        self.create_text(8, 11, text=self.title, anchor="w", fill=MUTED, font=(FONT, 7, "bold"))
        for y in (25, 38, 51):
            self.create_line(7, y, width - 8, y, fill="#102a33")
        self._draw_series(self.primary, CYAN, 21, 55, width)
        if self.secondary:
            self._draw_series(self.secondary, MINT, 21, 55, width)

    def _draw_series(self, data: deque[float], colour: str, top: int, bottom: int, width: int) -> None:
        if len(data) < 2:
            return
        scale = max(max(data, default=0.0), 1.0)
        points: list[float] = []
        for index, value in enumerate(data):
            x = 8 + index * ((width - 18) / (len(data) - 1))
            y = bottom - ((value / scale) * (bottom - top))
            points.extend((x, y))
        self.create_line(*points, fill=colour, width=1, smooth=True)


class MemoryMatrix(tk.Canvas):
    """Heat-map whose cells are driven by the RAM of real running executables."""

    def __init__(self, master: tk.Misc) -> None:
        super().__init__(master, width=243, height=136, bg=PANEL, highlightthickness=0)
        self.rows: list[dict[str, object]] = []
        self.redraw()

    def set_rows(self, rows: list[dict[str, object]]) -> None:
        self.rows = rows[:30]
        self.redraw()

    def redraw(self) -> None:
        self.delete("all")
        self.create_rectangle(0, 0, 242, 135, fill=PANEL, outline="")
        self.create_text(8, 10, text="MEMORY HEAP & THREAD MATRIX", anchor="w", fill=TEXT,
                         font=(FONT, 8, "bold"))
        self.create_text(8, 23, text="RSS intensity // live executable map", anchor="w", fill=MUTED,
                         font=(FONT, 6))
        max_rss = max((float(row["rss"]) for row in self.rows), default=1.0)
        for index in range(48):
            column, row = index % 12, index // 12
            x, y = 9 + column * 12, 34 + row * 15
            data = self.rows[index % len(self.rows)] if self.rows else None
            ratio = float(data["rss"]) / max_rss if data else 0.0
            if ratio > 0.70:
                colour = AMBER
            elif ratio > 0.32:
                colour = MINT
            elif ratio > 0.08:
                colour = CYAN_DIM
            else:
                colour = "#12303a"
            self.create_rectangle(x, y, x + 8, y + 10, fill=colour, outline="#1d4a55")
        if self.rows:
            top = self.rows[0]
            self.create_text(160, 50, text="TOP EXEC", anchor="w", fill=MUTED, font=(FONT, 7, "bold"))
            self.create_text(160, 66, text=short_text(str(top["name"]), 13), anchor="w", fill=CYAN,
                             font=(FONT, 7, "bold"))
            self.create_text(160, 80, text=bytes_text(float(top["rss"])), anchor="w", fill=TEXT,
                             font=(FONT, 9, "bold"))
            self.create_text(160, 96, text=f"{top['threads']} threads", anchor="w", fill=MINT,
                             font=(FONT, 7))


class OrbitGlobe(tk.Canvas):
    """A deliberately separate black mini-panel with a rotating earth."""

    def __init__(self, master: tk.Misc) -> None:
        super().__init__(master, width=94, height=136, bg=PANEL, highlightthickness=0)
        self.phase = 0.0
        self._build_items()

    def _build_items(self) -> None:
        self.create_rectangle(1, 1, 92, 134, fill=BLACK, outline=BORDER)
        self.create_text(47, 12, text="EARTH LINK", fill=MUTED, font=(FONT, 7, "bold"))
        self.cx, self.cy, self.radius = 47, 65, 30
        self.create_oval(self.cx - self.radius, self.cy - self.radius, self.cx + self.radius, self.cy + self.radius,
                         outline=CYAN, width=1)
        self.create_arc(self.cx - self.radius, self.cy - 16, self.cx + self.radius, self.cy + 16,
                        start=0, extent=180, outline=GRID)
        self.create_arc(self.cx - self.radius, self.cy - 16, self.cx + self.radius, self.cy + 16,
                        start=180, extent=180, outline=GRID)
        self.create_line(self.cx - self.radius + 1, self.cy, self.cx + self.radius - 1, self.cy, fill=CYAN_DIM)
        self.longitude_a = self.create_arc(27, 35, 67, 95, start=90, extent=180, outline=MINT)
        self.longitude_b = self.create_arc(27, 35, 67, 95, start=270, extent=180, outline=CYAN_DIM)
        self.beacon = self.create_oval(0, 0, 0, 0, fill=AMBER, outline="")
        self.satellite = self.create_oval(0, 0, 0, 0, fill=TEXT, outline="")
        self.create_text(47, 111, text="ORBITING", fill=CYAN, font=(FONT, 7, "bold"))
        self.create_text(47, 123, text="LOCAL NODE", fill=MINT, font=(FONT, 6))
        self._position_dynamic_items()

    def animate(self) -> None:
        self.phase = time.monotonic() * 1.1
        self._position_dynamic_items()

    def _position_dynamic_items(self) -> None:
        shift = math.sin(self.phase) * 11
        self.coords(self.longitude_a, self.cx - 20 + shift, self.cy - self.radius,
                    self.cx + 20 + shift, self.cy + self.radius)
        self.coords(self.longitude_b, self.cx - 20 - shift, self.cy - self.radius,
                    self.cx + 20 - shift, self.cy + self.radius)
        beacon_x = self.cx + math.cos(self.phase * 1.7) * 16
        beacon_y = self.cy + math.sin(self.phase * 1.25) * 10
        self.coords(self.beacon, beacon_x - 2, beacon_y - 2, beacon_x + 2, beacon_y + 2)
        satellite_x = self.cx + math.cos(self.phase * 1.2) * 39
        satellite_y = self.cy + math.sin(self.phase * 1.2) * 39
        self.coords(self.satellite, satellite_x - 1.5, satellite_y - 1.5,
                    satellite_x + 1.5, satellite_y + 1.5)


class RateGraph(tk.Canvas):
    """Right-column graph for download and upload speed."""

    def __init__(self, master: tk.Misc) -> None:
        super().__init__(master, height=109, bg=PANEL, highlightthickness=0)
        self.down: deque[float] = deque([0.0] * 32, maxlen=32)
        self.up: deque[float] = deque([0.0] * 32, maxlen=32)
        self.redraw()

    def set_values(self, down: deque[float], up: deque[float]) -> None:
        self.down, self.up = deque(down, maxlen=32), deque(up, maxlen=32)
        self.redraw()

    def redraw(self) -> None:
        self.delete("all")
        width = max(self.winfo_width(), 337)
        self.create_rectangle(1, 1, width - 2, 107, fill=PANEL, outline=BORDER)
        self.create_text(9, 11, text="NETWORK RATE & PACKET GRAPH", anchor="w", fill=TEXT,
                         font=(FONT, 8, "bold"))
        self.create_text(9, 24, text="CYAN ↓ DOWNLOAD     MINT ↑ UPLOAD", anchor="w", fill=MUTED,
                         font=(FONT, 6, "bold"))
        top, bottom = 31, 97
        for x in range(10, width - 8, 28):
            self.create_line(x, top, x, bottom, fill="#102c35")
        for y in range(top, bottom + 1, 16):
            self.create_line(10, y, width - 9, y, fill="#102c35")
        scale = max(max(self.down, default=0.0), max(self.up, default=0.0), 1024.0)
        self._line(self.down, CYAN, width, top, bottom, scale)
        self._line(self.up, MINT, width, top, bottom, scale)

    def _line(self, values: deque[float], colour: str, width: int, top: int, bottom: int, scale: float) -> None:
        points: list[float] = []
        for index, value in enumerate(values):
            x = 10 + index * ((width - 20) / max(len(values) - 1, 1))
            y = bottom - value / scale * (bottom - top)
            points.extend((x, y))
        if len(points) > 3:
            self.create_line(*points, fill=colour, width=1, smooth=True)


class CoreGrid(tk.Canvas):
    """Real per-core percentages laid out like a resource-matrix panel."""

    def __init__(self, master: tk.Misc) -> None:
        super().__init__(master, height=112, bg=PANEL, highlightthickness=0)
        self.values: list[float] = []
        self.redraw()

    def set_values(self, values: list[float]) -> None:
        self.values = values[:16]
        self.redraw()

    def redraw(self) -> None:
        self.delete("all")
        width = max(self.winfo_width(), 337)
        self.create_rectangle(1, 1, width - 2, 110, fill=PANEL, outline=BORDER)
        self.create_text(9, 11, text="CPU CORE LOAD MATRIX", anchor="w", fill=TEXT, font=(FONT, 8, "bold"))
        cells = self.values or [0.0] * 8
        columns = min(8, max(1, len(cells)))
        cell_width = (width - 18) / columns
        for index, value in enumerate(cells):
            row, column = divmod(index, columns)
            x, y = 9 + column * cell_width, 24 + row * 39
            if value >= 85:
                colour = RED
            elif value >= 60:
                colour = AMBER
            else:
                colour = MINT if value >= 25 else CYAN
            self.create_rectangle(x, y, x + cell_width - 5, y + 31, fill="#10242d", outline=GRID)
            self.create_text(x + 7, y + 9, text=f"C{index + 1}", anchor="w", fill=MUTED, font=(FONT, 7))
            self.create_text(x + cell_width - 9, y + 20, text=f"{value:.0f}%", anchor="e", fill=colour,
                             font=(FONT, 8, "bold"))


class ResourceMap(tk.Canvas):
    """Lower central resource-flow map, powered by process RAM and network telemetry."""

    def __init__(self, master: tk.Misc) -> None:
        super().__init__(master, bg=PANEL, highlightthickness=0)
        self.rows: list[dict[str, object]] = []
        self.down = 0.0
        self.up = 0.0
        self.phase = 0.0
        self.redraw()

    def set_data(self, rows: list[dict[str, object]], down: float, up: float) -> None:
        self.rows, self.down, self.up = rows[:7], down, up
        self.redraw()

    def animate(self) -> None:
        self.phase += 0.08
        self.redraw()

    def redraw(self) -> None:
        self.delete("all")
        width, height = max(self.winfo_width(), 598), max(self.winfo_height(), 206)
        self.create_rectangle(1, 1, width - 2, height - 2, fill=PANEL, outline=BORDER)
        self.create_text(10, 12, text="RESOURCE FLOW & EXECUTABLE ACTIVITY", anchor="w", fill=TEXT,
                         font=(FONT, 8, "bold"))
        self.create_text(10, 26, text="LIVE MEMORY NODES  //  LOCAL NETWORK RATE  //  PROCESS PRIORITY", anchor="w",
                         fill=MUTED, font=(FONT, 6))
        # Network pulse line on the left.
        base_y = 66
        self.create_text(10, 43, text=f"NET  ↓ {bytes_text(self.down)}/s   ↑ {bytes_text(self.up)}/s", anchor="w",
                         fill=CYAN, font=(FONT, 7, "bold"))
        points: list[float] = []
        for index in range(34):
            x = 11 + index * 5
            wave = math.sin(self.phase * 4 + index * 0.9) * (4 + (self.down + self.up) / 400000)
            points.extend((x, base_y + wave))
        self.create_line(*points, fill=CYAN, width=1)
        self.create_line(10, base_y, 180, base_y, fill=GRID)

        # The centre network represents the actual highest-RAM executable nodes.
        hub_x, hub_y = 255, 111
        self.create_oval(hub_x - 7, hub_y - 7, hub_x + 7, hub_y + 7, fill=CYAN, outline=TEXT)
        self.create_text(hub_x, hub_y + 18, text="LOCAL", fill=MUTED, font=(FONT, 6, "bold"))
        max_rss = max((float(row["rss"]) for row in self.rows), default=1.0)
        for index, item in enumerate(self.rows):
            angle = math.radians(-118 + index * 39)
            distance = 76
            x, y = hub_x + math.cos(angle) * distance, hub_y + math.sin(angle) * distance
            ratio = float(item["rss"]) / max_rss
            colour = AMBER if ratio > 0.7 else MINT if ratio > 0.3 else CYAN
            self.create_line(hub_x, hub_y, x, y, fill=CYAN_DIM)
            radius = 4 + ratio * 5
            self.create_rectangle(x - radius, y - radius, x + radius, y + radius, fill=colour, outline=TEXT)
            self.create_text(x, y + 13, text=short_text(str(item["name"]), 10), fill=MUTED, font=(FONT, 6))

        # Right-hand circular scanner.
        cx, cy, radius = width - 104, 111, 67
        for item_radius in (22, 44, 66):
            self.create_oval(cx - item_radius, cy - item_radius, cx + item_radius, cy + item_radius,
                             outline=CYAN_DIM)
        self.create_line(cx - radius, cy, cx + radius, cy, fill=GRID)
        self.create_line(cx, cy - radius, cx, cy + radius, fill=GRID)
        sweep = math.radians(self.phase * 120)
        self.create_line(cx, cy, cx + math.cos(sweep) * 64, cy + math.sin(sweep) * 64, fill=MINT, width=2)
        self.create_oval(cx - 4, cy - 4, cx + 4, cy + 4, fill=CYAN, outline="")
        self.create_text(cx, height - 14, text="LIVE RESOURCE SCANNER", fill=MUTED, font=(FONT, 6, "bold"))


class TrendPanel(tk.Canvas):
    """Scrolling 60-second charts for CPU, RAM and network."""
    CHARTS = (("CPU %", (("cpu", CYAN, "#0d3a44"),)), ("RAM %", (("ram", MINT, "#0f3a2c"),)),
              ("NETWORK", (("down", CYAN, "#0d3a44"), ("up", AMBER, "#3a2f16"))))

    def __init__(self, master: tk.Misc) -> None:
        super().__init__(master, bg=BG, highlightthickness=0)
        self.data = {key: deque(maxlen=123) for key in ("cpu", "ram", "down", "up")}
        self.stamp = time.monotonic()
        self.total_down = self.total_up = 0.0
        self.size = (0, 0)
        self.items: dict = {}

    def push(self, cpu: float, ram: float, down: float, up: float) -> None:
        now = time.monotonic()
        self.total_down += down * (now - self.stamp)
        self.total_up += up * (now - self.stamp)
        self.stamp = now
        for key, value in zip(("cpu", "ram", "down", "up"), (cpu, ram, down, up)):
            self.data[key].append(value)
        if self.items:
            self._labels()

    def _build(self) -> None:
        self.delete("all")
        width, height = self.size
        band = height / 3
        for index, (title, series) in enumerate(self.CHARTS):
            top = index * band
            self.create_rectangle(2, top + 2, width - 3, top + band - 2, fill=BLACK, outline=BORDER)
            self.create_text(12, top + 14, text=title, anchor="w", fill=TEXT, font=(FONT, 9, "bold"))
            for step in range(1, 12):
                x = 10 + step * (width - 20) / 12
                self.create_line(x, top + 27, x, top + band - 7, fill="#0b1c24")
            for y in (top + 27, top + (band + 20) / 2, top + band - 7):
                self.create_line(10, y, width - 10, y, fill=GRID)
            for number, (key, colour, shade) in enumerate(series):
                self.items[key] = (self.create_polygon(0, 0, 0, 0, 0, 0, fill=shade if not number else "", outline=""),
                                   self.create_line(0, 0, 0, 0, fill=shade, width=6),
                                   self.create_line(0, 0, 0, 0, fill=colour, width=2),
                                   self.create_oval(0, 0, 0, 0, fill=colour, outline=""),
                                   self.create_text(90 + number * (width - 100) / 2, top + 14, anchor="w",
                                                    fill=colour, font=(FONT, 8, "bold")))
        self._labels()

    def _labels(self) -> None:
        for key, values in self.data.items():
            if not values:
                continue
            now = values[-1]
            recent = list(values)[-21:-1] or [now]
            change = now - sum(recent) / len(recent)
            limit = 2.0 if key in ("cpu", "ram") else 5120.0
            arrow = "▲ UP" if change > limit else "▼ DOWN" if change < -limit else "■ STEADY"
            if key in ("cpu", "ram"):
                text = f"{now:.0f}%   avg {sum(values) / len(values):.0f}%   max {max(values):.0f}%   {arrow}"
            else:
                total = self.total_down if key == "down" else self.total_up
                text = f"{'↓' if key == 'down' else '↑'} {bytes_text(now)}/s  total {bytes_text(total)}  {arrow}"
            self.itemconfigure(self.items[key][4], text=text)

    def animate(self) -> None:
        size = (self.winfo_width(), self.winfo_height())
        if size[0] < 50:
            return
        if size != self.size:
            self.size = size
            self._build()
        width, height = size
        band = height / 3
        step = (width - 20) / 120
        shift = min(1.0, (time.monotonic() - self.stamp) / 0.5)
        peak = max([*self.data["down"], *self.data["up"], 10240.0])
        for index, (_, series) in enumerate(self.CHARTS):
            base, high = index * band + band - 7, index * band + 29
            scale = peak if index == 2 else 100.0
            for key, _colour, _shade in series:
                values = self.data[key]
                if len(values) < 2:
                    continue
                points = []
                count = len(values)
                for i, value in enumerate(values):
                    x = width - 10 - (count - 2 - i + shift) * step
                    points += [max(10, x), base - min(value / scale, 1) * (base - high)]
                area, glow, line, dot, _ = self.items[key]
                self.coords(area, points[0], base, *points, points[-2], base)
                self.coords(glow, *points)
                self.coords(line, *points)
                self.coords(dot, points[-2] - 3, points[-1] - 3, points[-2] + 3, points[-1] + 3)


class CompactSummary(tk.Canvas):
    """The intentionally minimal view shown when the dashboard is collapsed."""

    def __init__(self, master: tk.Misc) -> None:
        super().__init__(master, width=515, height=112, bg=BG, highlightthickness=0)
        self.name, self.rss, self.threads = "SCANNING…", "—", "—"
        self.cpu, self.ram, self.down, self.up = 0.0, 0.0, 0.0, 0.0
        self.redraw()

    def set(self, name: str, rss: str, threads: int, cpu: float, ram: float, down: float, up: float) -> None:
        self.name, self.rss, self.threads = name, rss, str(threads)
        self.cpu, self.ram, self.down, self.up = cpu, ram, down, up
        self.redraw()

    def redraw(self) -> None:
        self.delete("all")
        width = max(self.winfo_width(), 515)
        self.create_rectangle(1, 1, width - 2, 110, fill=PANEL, outline=BORDER)
        self.create_text(12, 14, text="COMPACT // PEAK MEMORY EXECUTABLE", anchor="w", fill=AMBER,
                         font=(FONT, 8, "bold"))
        self.create_text(13, 42, text=short_text(self.name, 36), anchor="w", fill=TEXT,
                         font=(FONT, 15, "bold"))
        self.create_text(13, 63, text=f"RAM {self.rss}    THREADS {self.threads}", anchor="w", fill=MINT,
                         font=(FONT, 8, "bold"))
        items = (("CPU", self.cpu, CYAN), ("RAM", self.ram, MINT))
        for index, (label, percent, colour) in enumerate(items):
            x = 306 + index * 88
            self.create_text(x, 26, text=label, fill=MUTED, font=(FONT, 7, "bold"))
            self.create_oval(x - 23, 35, x + 23, 81, outline=GRID, width=5)
            self.create_arc(x - 23, 35, x + 23, 81, start=90, extent=-percent * 3.6,
                            outline=colour, style="arc", width=5)
            self.create_text(x, 58, text=f"{percent:.0f}%", fill=colour, font=(FONT, 8, "bold"))
        self.create_text(width - 10, 98, text=f"NET ↓{bytes_text(self.down)}/s  ↑{bytes_text(self.up)}/s",
                         anchor="e", fill=CYAN, font=(FONT, 7, "bold"))


class NexusMonitor(tk.Tk):
    FULL_WIDTH = 1200
    FULL_HEIGHT = 670
    COMPACT_WIDTH = 540
    COMPACT_HEIGHT = 154

    def __init__(self) -> None:
        super().__init__()
        self.title("NEXUS_OS Monitor")
        self.configure(bg=BG)
        self.overrideredirect(True)
        self.attributes("-topmost", True)
        self.resizable(False, False)
        x = max(0, self.winfo_screenwidth() - self.FULL_WIDTH - 18)
        y = max(0, self.winfo_screenheight() - self.FULL_HEIGHT - 55)
        self.geometry(f"{self.FULL_WIDTH}x{self.FULL_HEIGHT}+{x}+{y}")

        self.drag_x = 0
        self.drag_y = 0
        self.compact_mode = False
        self.last_net = psutil.net_io_counters()
        self.last_net_time = time.monotonic()
        self.net_down: deque[float] = deque([0.0] * 32, maxlen=32)
        self.net_up: deque[float] = deque([0.0] * 32, maxlen=32)
        self.cpu_history: deque[float] = deque([0.0] * 26, maxlen=26)
        self.ram_history: deque[float] = deque([0.0] * 26, maxlen=26)
        self.processes: dict[str, dict[str, object]] = {}
        self.rows: list[dict[str, object]] = []
        self.last_process_refresh = 0.0

        self._configure_style()
        self._build_ui()
        psutil.cpu_percent(interval=None, percpu=True)
        self.inbox = mp.Queue()
        mp.Process(target=sample_system, args=(self.inbox,), daemon=True).start()
        self.refresh()
        self.animate()

    def _configure_style(self) -> None:
        style = ttk.Style(self)
        style.theme_use("clam")
        style.configure("Nexus.Treeview", background=PANEL, fieldbackground=PANEL, foreground=TEXT,
                        rowheight=22, borderwidth=0, font=(FONT, 8))
        style.configure("Nexus.Treeview.Heading", background=PANEL_ALT, foreground=CYAN,
                        relief="flat", font=(FONT, 7, "bold"), padding=(5, 5))
        style.map("Nexus.Treeview", background=[("selected", "#16404a")], foreground=[("selected", TEXT)])

    def _panel(self, master: tk.Misc, **pack: object) -> tk.Frame:
        shell = tk.Frame(master, bg=BORDER, padx=1, pady=1)
        shell.pack(**pack)
        panel = tk.Frame(shell, bg=PANEL)
        panel.pack(fill="both", expand=True)
        return panel

    def _build_ui(self) -> None:
        outer = tk.Frame(self, bg=BORDER, padx=1, pady=1)
        outer.pack(fill="both", expand=True)
        self.content = tk.Frame(outer, bg=BG)
        self.content.pack(fill="both", expand=True)

        header = tk.Frame(self.content, bg=HEADER, height=30)
        header.pack(fill="x")
        header.pack_propagate(False)
        icon = tk.Label(header, text="◉", bg=HEADER, fg=CYAN, font=(FONT, 11, "bold"))
        icon.pack(side="left", padx=(10, 6))
        title = tk.Label(header, text="CYBER_OS // ADVANCED KERNEL & PROCESS TASK MANAGER v1.0  [LOCAL_NODE_X9]",
                         bg=HEADER, fg=TEXT, font=(FONT, 8, "bold"), anchor="w")
        title.pack(side="left", fill="y")
        for widget in (header, icon, title):
            widget.bind("<ButtonPress-1>", self.start_drag)
            widget.bind("<B1-Motion>", self.drag)
        self.compact_button = tk.Button(header, text="—", command=self.toggle_compact, bg=HEADER, fg=CYAN,
                                        activebackground=PANEL_ALT, activeforeground=TEXT, bd=0, width=3,
                                        font=(FONT, 10, "bold"), cursor="hand2")
        self.compact_button.pack(side="right", padx=(0, 2))
        tk.Button(header, text="×", command=self.destroy, bg=HEADER, fg=MUTED, activebackground=PANEL_ALT,
                  activeforeground=AMBER, bd=0, width=3, font=(FONT, 10, "bold"), cursor="hand2").pack(
                      side="right", padx=(0, 3)
                  )

        self.dashboard = tk.Frame(self.content, bg=BG)
        self._build_dashboard()
        self.dashboard.pack(fill="both", expand=True)
        self.compact_view = tk.Frame(self.content, bg=BG)
        self.compact_summary = CompactSummary(self.compact_view)
        self.compact_summary.pack(fill="both", expand=True, padx=10, pady=8)

    def _build_dashboard(self) -> None:
        nav = tk.Frame(self.dashboard, bg=HEADER, height=33)
        nav.pack(fill="x", padx=8, pady=(7, 0))
        nav.pack_propagate(False)
        nav_items = ("☷  PROCESSES [ACTIVE]", "⌁  NETWORK & PACKETS", "≋  THREAD MEMORY",
                     "⌁  PORT MONITOR", "▦  RESOURCE MATRIX", "▣  SYSTEM LOGS", "▤  TERMINAL SHELL")
        for index, item in enumerate(nav_items):
            colour = CYAN if index == 0 else MUTED
            tk.Label(nav, text=item, bg=HEADER, fg=colour, font=(FONT, 7, "bold"), padx=9).pack(side="left", pady=8)
        tk.Label(nav, text="● REAL-TIME LOCAL MONITOR", bg="#102c31", fg=MINT, font=(FONT, 7, "bold"),
                 padx=8).pack(side="right", padx=7, pady=6)

        stats = tk.Frame(self.dashboard, bg=BG, height=69)
        stats.pack(fill="x", padx=8, pady=(5, 5))
        stats.pack_propagate(False)
        self.cpu_tile = StatTile(stats, "CPU", CYAN, 125)
        self.ram_tile = StatTile(stats, "RAM", MINT, 140)
        self.net_tile = StatTile(stats, "NET", CYAN, 145)
        self.exec_tile = StatTile(stats, "EXECUTABLES", AMBER, 145)
        self.uptime_tile = StatTile(stats, "SYSTEM UPTIME", MINT, 175)
        self.cpu_spark = LineGraph(stats, "SYSTEM LOAD", 160)
        self.net_spark = LineGraph(stats, "NETWORK FLOW", 160)
        for widget in (self.cpu_tile, self.ram_tile, self.net_tile, self.exec_tile, self.uptime_tile,
                       self.cpu_spark, self.net_spark):
            widget.pack(side="left", fill="y", padx=2)

        body = tk.Frame(self.dashboard, bg=BG)
        body.pack(fill="both", expand=True, padx=8, pady=(0, 8))
        self._build_left_column(body)
        self._build_mid_column(body)
        self._build_right_column(body)

    def _build_left_column(self, body: tk.Frame) -> None:
        left = tk.Frame(body, bg=BG, width=164)
        left.pack(side="left", fill="y", padx=(0, 5))
        left.pack_propagate(False)
        category = self._panel(left, fill="both", expand=True)
        tk.Label(category, text="PROCESS TREE CATEGORY", bg=PANEL, fg=TEXT, font=(FONT, 8, "bold"),
                 anchor="w").pack(fill="x", padx=10, pady=(9, 7))
        entries = (("◉", "All Executables", CYAN), ("◌", "User Applications", TEXT),
                   ("◆", "Background Tasks", AMBER), ("⌁", "Network Services", MINT),
                   ("▣", "System Processes", MUTED), ("◇", "Thread Activity", CYAN),
                   ("◈", "Protected Nodes", MINT))
        for symbol, text, colour in entries:
            line = tk.Frame(category, bg=PANEL_ALT if text == "All Executables" else PANEL, height=31)
            line.pack(fill="x", padx=6, pady=1)
            line.pack_propagate(False)
            tk.Label(line, text=symbol, bg=line["bg"], fg=colour, font=(FONT, 10)).pack(side="left", padx=7)
            tk.Label(line, text=text, bg=line["bg"], fg=TEXT if text == "All Executables" else MUTED,
                     font=(FONT, 8), anchor="w").pack(side="left", fill="x", expand=True)

        terminal = self._panel(left, fill="x", pady=(5, 0))
        tk.Label(terminal, text="LOCAL SYSTEM TERMINAL", bg=PANEL, fg=MUTED, font=(FONT, 7, "bold"),
                 anchor="w").pack(fill="x", padx=8, pady=(6, 3))
        self.log_label = tk.Label(terminal, text="[+] monitor online\n[+] scanning executable nodes\n[+] refresh interval: 1 sec",
                                  bg=PANEL, fg=MINT, justify="left", anchor="w", font=(FONT, 7), height=5)
        self.log_label.pack(fill="x", padx=8, pady=(0, 6))

    def _build_mid_column(self, body: tk.Frame) -> None:
        mid = tk.Frame(body, bg=BG)
        mid.pack(side="left", fill="both", expand=True, padx=(0, 5))
        tasks = self._panel(mid, fill="x")
        tasks.configure(height=205)
        tasks.pack_propagate(False)
        top = tk.Frame(tasks, bg=PANEL, height=29)
        top.pack(fill="x")
        top.pack_propagate(False)
        tk.Label(top, text="ADVANCED TASK TABLE", bg=PANEL, fg=TEXT, font=(FONT, 8, "bold")).pack(
            side="left", padx=9, pady=7
        )
        self.task_count = tk.Label(top, text="SCANNING", bg=PANEL_ALT, fg=CYAN, font=(FONT, 7, "bold"), padx=7)
        self.task_count.pack(side="right", padx=5, pady=4)
        tk.Button(top, text="TERMINATE SELECTED", command=self.stop_selected_process, bg="#17303a", fg=AMBER,
                  activebackground="#224653", activeforeground=TEXT, bd=0, font=(FONT, 7, "bold"), padx=7,
                  cursor="hand2").pack(side="right", padx=3, pady=4)

        table_shell = tk.Frame(tasks, bg=GRID, padx=1, pady=1)
        table_shell.pack(fill="both", expand=True, padx=7, pady=(0, 7))
        columns = ("pid", "process", "state", "cpu", "memory", "threads", "owner")
        self.tree = ttk.Treeview(table_shell, columns=columns, show="headings", height=9,
                                 style="Nexus.Treeview", selectmode="browse")
        headings = {"pid": "PID", "process": "TASK / PROCESS", "state": "STATUS", "cpu": "CPU %",
                    "memory": "MEMORY", "threads": "THREADS", "owner": "OWNER"}
        widths = {"pid": 43, "process": 142, "state": 74, "cpu": 48, "memory": 67, "threads": 62, "owner": 72}
        for column in columns:
            self.tree.heading(column, text=headings[column])
            self.tree.column(column, width=widths[column], anchor="center" if column != "process" else "w",
                             stretch=column == "process")
        scroll = ttk.Scrollbar(table_shell, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        self.tree.bind("<Double-1>", lambda _event: self.stop_selected_process())
        self.tree.bind("<<TreeviewSelect>>", self.show_selected_process)

        resource = self._panel(mid, fill="both", expand=True, pady=(5, 0))
        self.trends = TrendPanel(resource)
        self.trends.pack(fill="both", expand=True)

    def _build_right_column(self, body: tk.Frame) -> None:
        right = tk.Frame(body, bg=BG, width=350)
        right.pack(side="left", fill="y")
        right.pack_propagate(False)
        matrix = self._panel(right, fill="x")
        matrix.configure(height=139)
        matrix.pack_propagate(False)
        self.memory_matrix = MemoryMatrix(matrix)
        self.memory_matrix.pack(side="left", fill="both", expand=True)
        self.globe = OrbitGlobe(matrix)
        self.globe.pack(side="right", fill="y", padx=(0, 3))

        network = self._panel(right, fill="x", pady=(5, 0))
        network.configure(height=111)
        network.pack_propagate(False)
        self.rate_graph = RateGraph(network)
        self.rate_graph.pack(fill="both", expand=True)

        cores = self._panel(right, fill="x", pady=(5, 0))
        cores.configure(height=114)
        cores.pack_propagate(False)
        self.core_grid = CoreGrid(cores)
        self.core_grid.pack(fill="both", expand=True)

        action = self._panel(right, fill="both", expand=True, pady=(5, 0))
        tk.Label(action, text="QUICK PROCESS ACTIONS", bg=PANEL, fg=TEXT, font=(FONT, 8, "bold"),
                 anchor="w").pack(fill="x", padx=9, pady=(8, 5))
        tk.Label(action, text="Select a row in the task table, then terminate it.\nWindows may protect system-owned processes.",
                 bg=PANEL, fg=MUTED, justify="left", anchor="w", font=(FONT, 7)).pack(fill="x", padx=9)
        tk.Button(action, text="TERMINATE SELECTED PROCESS", command=self.stop_selected_process,
                  bg="#17303a", fg=AMBER, activebackground="#224653", activeforeground=TEXT, bd=0,
                  font=(FONT, 8, "bold"), padx=8, pady=5, cursor="hand2").pack(anchor="w", padx=9, pady=8)

    def start_drag(self, event: tk.Event) -> None:
        self.drag_x = event.x_root - self.winfo_x()
        self.drag_y = event.y_root - self.winfo_y()

    def drag(self, event: tk.Event) -> None:
        self.geometry(f"+{event.x_root - self.drag_x}+{event.y_root - self.drag_y}")

    def toggle_compact(self) -> None:
        self.compact_mode = not self.compact_mode
        x, y = self.winfo_x(), self.winfo_y()
        if self.compact_mode:
            self.dashboard.pack_forget()
            self.compact_view.pack(fill="both", expand=True)
            self.compact_button.configure(text="▣")
            self.geometry(f"{self.COMPACT_WIDTH}x{self.COMPACT_HEIGHT}+{x}+{y}")
        else:
            self.compact_view.pack_forget()
            self.dashboard.pack(fill="both", expand=True)
            self.compact_button.configure(text="—")
            self.geometry(f"{self.FULL_WIDTH}x{self.FULL_HEIGHT}+{x}+{y}")

    def update_process_table(self, rows: list[dict[str, object]]) -> None:
        keep = {str(row["pid"]) for row in rows[:100]}
        for item in self.tree.get_children():
            if item not in keep:
                self.tree.delete(item)
        self.processes.clear()
        for index, row in enumerate(rows[:100]):
            item = str(row["pid"])
            values = (row["pid"], short_text(str(row["name"]), 24),
                      str(row["status"]).replace("SLEEPING", "IDLE")[:10], f"{row['cpu']:.1f}",
                      bytes_text(float(row["rss"])), row["threads"], row["owner"])
            if self.tree.exists(item):
                self.tree.item(item, values=values)
                self.tree.move(item, "", index)
            else:
                self.tree.insert("", index, iid=item, values=values)
            self.processes[item] = row
        self.task_count.configure(text=f"{len(rows)} EXECUTABLES")

    def show_selected_process(self, _event: tk.Event | None = None) -> None:
        selected = self.tree.selection()
        if not selected:
            return
        row = self.processes.get(selected[0])
        if row:
            self.log_label.configure(text=(
                f"[+] selected: {short_text(str(row['name']), 21)}\n"
                f"[+] path: {short_text(str(row['exe']), 23)}\n"
                f"[+] pid {row['pid']} // {row['threads']} threads"
            ))

    def stop_selected_process(self) -> None:
        selected = self.tree.selection()
        if not selected:
            messagebox.showinfo("NEXUS_OS", "Select an executable from the task table first.", parent=self)
            return
        row = self.processes.get(selected[0])
        if not row:
            return
        pid = int(row["pid"])
        if str(row["name"]).lower() in {"csrss.exe", "wininit.exe", "winlogon.exe", "services.exe", "lsass.exe",
                                        "smss.exe", "svchost.exe", "dwm.exe", "explorer.exe"}:
            messagebox.showwarning("NEXUS_OS", "This is an essential Windows process.", parent=self)
            return
        if pid == os.getpid():
            messagebox.showwarning("NEXUS_OS", "The dashboard cannot terminate itself.", parent=self)
            return
        try:
            if not messagebox.askyesno(
                "Terminate process?",
                f"Terminate {row['name']} (PID {pid})?\n\nUnsaved work in that application may be lost.",
                icon="warning", parent=self,
            ):
                return
            process = psutil.Process(pid)
            process.terminate()
            try:
                process.wait(timeout=2)
            except psutil.TimeoutExpired:
                process.kill()
        except psutil.NoSuchProcess:
            messagebox.showinfo("NEXUS_OS", "That process has already ended.", parent=self)
        except psutil.AccessDenied:
            messagebox.showerror("Permission denied", "Windows protected this process.", parent=self)
        except psutil.Error as error:
            messagebox.showerror("Could not terminate process", str(error), parent=self)

    def refresh(self) -> None:
        if not self.winfo_exists():
            return
        fast, procs = [], None
        try:
            while True:
                kind, data = self.inbox.get_nowait()
                if kind == "fast":
                    fast.append(data)
                else:
                    procs = data
        except queue.Empty:
            pass
        if procs is not None:
            self.rows = procs
            self.update_process_table(self.rows)
            self.memory_matrix.set_rows(self.rows)
        for cores, memory, down, up in fast:
            self._show(cores, memory, down, up)
        self.after(50, self.refresh)

    def _show(self, per_core, memory, down, up) -> None:
        cpu = sum(per_core) / len(per_core)
        self.net_down.append(down)
        self.net_up.append(up)
        self.cpu_history.append(cpu)
        top = self.rows[0] if self.rows else {"name": "SCANNING…", "rss": 0, "threads": 0}
        uptime = int(time.time() - psutil.boot_time())
        hours, remainder = divmod(uptime, 3600)
        minutes = remainder // 60
        self.cpu_tile.set(f"{cpu:.0f}%", "LIVE PROCESSOR", cpu)
        self.ram_tile.set(f"{bytes_text(memory.used)} / {bytes_text(memory.total)}", f"{memory.percent:.0f}% IN USE", memory.percent)
        self.net_tile.set(f"↓ {bytes_text(down)}/s", f"↑ {bytes_text(up)}/s", min(100, (down + up) / 300000))
        self.exec_tile.set(str(len(self.rows)), f"TOP: {short_text(str(top['name']), 11)}", min(100, len(self.rows) * 2))
        self.uptime_tile.set(f"{hours}h {minutes}m", "SYSTEM ONLINE", min(100, hours % 100))
        self.cpu_spark.set_values(self.cpu_history)
        self.net_spark.set_values(self.net_down, self.net_up)
        self.rate_graph.set_values(self.net_down, self.net_up)
        self.core_grid.set_values(per_core)
        self.trends.push(cpu, memory.percent, down, up)
        self.compact_summary.set(str(top["name"]), bytes_text(float(top["rss"])), int(top["threads"]),
                                 cpu, memory.percent, down, up)
        self.log_label.configure(text=(
            f"[+] monitor online\n[+] {len(self.rows)} executable nodes active\n"
            f"[+] top RAM: {short_text(str(top['name']), 19)}\n[+] net: ↓{bytes_text(down)}/s ↑{bytes_text(up)}/s"
        ))

    def animate(self) -> None:
        if not self.winfo_exists():
            return
        if not self.compact_mode:
            self.globe.animate()
        if not self.compact_mode:
            self.trends.animate()
        self.after(30, self.animate)


if __name__ == "__main__":
    mp.freeze_support()
    NexusMonitor().mainloop()