"""Mac 主机输入功率和墙端估计用电量。日账与硬件读数在同一事务中保存。"""

from __future__ import annotations

import re
import sqlite3
import subprocess
from contextlib import closing
from datetime import date, datetime, timedelta

TITLE = "主机用电（估算）"
PLATFORMS = ["darwin"]
INTERVAL = 15
UWH_PER_KWH = 1_000_000_000


def _read_meter():
    output = subprocess.check_output(
        ["/usr/sbin/ioreg", "-r", "-n", "AppleSmartBattery", "-d", "1", "-w", "0"],
        text=True, timeout=5,
    )
    telemetry = re.search(r'"PowerTelemetryData" = \{([^\n]+)\}', output)
    if not telemetry:
        return None
    fields = dict(re.findall(r'"(\w+)"=(\d+)', telemetry[1]))
    boot = re.search(r'"BootPathUpdated" = (\d+)', output)
    updated = re.search(r'"UpdateTime" = (\d+)', output)
    if not (boot and updated and "AccumulatedWallEnergyEstimate" in fields and "SystemPowerIn" in fields):
        return None
    return int(boot[1]), int(updated[1]), int(fields["AccumulatedWallEnergyEstimate"]), int(fields["SystemPowerIn"])


def _add_interval(db, start, end, energy):
    """按本地日界分摊两次读数间的增量；用整数微瓦时保留舍入余数。"""
    while start < end:
        day = date.fromtimestamp(start)
        midnight = datetime.combine(day + timedelta(days=1), datetime.min.time()).timestamp()
        stop = min(end, int(midnight))
        part = energy * (stop - start) // (end - start)
        db.execute(
            "INSERT INTO daily(day, uwh) VALUES (?, ?) "
            "ON CONFLICT(day) DO UPDATE SET uwh = daily.uwh + excluded.uwh",
            (day.isoformat(), part),
        )
        energy -= part
        start = stop


def _record(path, boot, stamp, counter, today):
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("CREATE TABLE IF NOT EXISTS daily (day TEXT PRIMARY KEY, uwh INTEGER NOT NULL)")
        db.execute("CREATE TABLE IF NOT EXISTS meter (id INTEGER PRIMARY KEY, boot INTEGER, stamp INTEGER, uwh INTEGER)")
        last = db.execute("SELECT boot, stamp, uwh FROM meter WHERE id = 1").fetchone()
        if last is None or stamp > last[1]:
            if last and boot == last[0] and counter >= last[2]:
                _add_interval(db, last[1], stamp, counter - last[2])
            db.execute("INSERT OR REPLACE INTO meter VALUES (1, ?, ?, ?)", (boot, stamp, counter))
        return db.execute(
            "SELECT coalesce(sum(CASE WHEN day = ? THEN uwh END), 0), coalesce(sum(uwh), 0) "
            "FROM daily WHERE day BETWEEN ? AND ?",
            (today.isoformat(), today.replace(day=1).isoformat(), today.isoformat()),
        ).fetchone()


def collect(ctx):
    reading = _read_meter()
    if reading is None:
        return {"items": [{"label": "计量", "value": "系统未提供电能读数"}]}
    boot, stamp, counter, input_mw = reading
    day, month = _record(ctx.data_dir / "energy.sqlite3", boot, stamp, counter, date.today())
    return {"items": [
        {"label": "输入功率", "value": round(input_mw / 1000, 1), "unit": "W"},
        {"label": "今日", "value": round(day / UWH_PER_KWH, 4), "unit": "度"},
        {"label": "本月", "value": round(month / UWH_PER_KWH, 4), "unit": "度"},
    ]}
