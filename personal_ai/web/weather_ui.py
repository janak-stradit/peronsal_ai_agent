"""Helpers for the weather cards: condition icons, the hourly temperature curve, day and hour labels."""
from __future__ import annotations

import re
from datetime import datetime

_ICONS = (("thunder", "⛈️"), ("hail", "🌨️"), ("snow", "❄️"), ("sleet", "🌨️"), ("freezing", "🌨️"),
          ("shower", "🌦️"), ("drizzle", "🌦️"), ("rain", "🌧️"), ("fog", "🌫️"), ("mist", "🌫️"), ("haze", "🌫️"),
          ("overcast", "☁️"), ("partly", "⛅"), ("mainly clear", "🌤️"), ("cloud", "☁️"), ("clear", "☀️"),
          ("sunny", "☀️"))


def icon(condition: str | None) -> str:
    text = (condition or "").lower()
    return next((emoji for key, emoji in _ICONS if key in text), "🌡️")


def num(v) -> str:
    return "–" if v is None else f"{v:.0f}" if isinstance(v, (int, float)) else str(v)


def hour(iso: str) -> str:
    try:
        return datetime.fromisoformat(iso).strftime("%H:%M")
    except (TypeError, ValueError):
        return ""


def weekday(iso: str, i: int) -> str:
    if i == 0:
        return "Today"
    try:
        return datetime.fromisoformat(iso).strftime("%a")
    except (TypeError, ValueError):
        return iso or ""


def spark(hourly: list[dict], every: int = 3, width: int = 640, height: int = 96) -> dict | None:
    """Points for an SVG temperature curve over the next 24 hours, labelled every `every` hours."""
    pts = [h for h in (hourly or [])[:24] if isinstance(h.get("temp"), (int, float))]
    if len(pts) < 2:
        return None
    temps = [h["temp"] for h in pts]
    lo, hi = min(temps), max(temps)
    span = (hi - lo) or 1
    top, bottom = 24, height - 10
    step = width / (len(pts) - 1)
    xy = [(round(i * step, 1), round(bottom - (t - lo) / span * (bottom - top), 1)) for i, t in enumerate(temps)]
    line = " ".join(f"{x},{y}" for x, y in xy)
    area = f"0,{height} {line} {width},{height}"
    labels = [{"x": min(max(x, 14), width - 14), "y": y - 8, "temp": num(t), "hour": hour(h["time"]),
               "rain": h.get("precip_chance")}
              for i, ((x, y), t, h) in enumerate(zip(xy, temps, pts)) if i % every == 0]
    return {"width": width, "height": height, "line": line, "area": area, "labels": labels}


def advice(summary_md: str | None) -> str:
    """The AI sentences at the top of a weather result (before the data lines), or ''."""
    text = (summary_md or "").strip()
    if not text or text.startswith(("**Now in", "## ")):
        return ""
    return re.split(r"\n\s*\n(?=\*\*Now in|## )", text, maxsplit=1)[0].strip()


def register(env) -> None:
    env.globals.update(wx_icon=icon, wx_num=num, wx_hour=hour, wx_day=weekday, wx_spark=spark, wx_advice=advice)
