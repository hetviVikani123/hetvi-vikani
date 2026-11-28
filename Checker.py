from __future__ import annotations

import argparse
import csv
import math
import statistics
import sys
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Dict, List, Optional, Tuple


FLAG_COLUMNS = [
    "station_id",
    "channel",
    "start_utc",
    "end_utc",
    "issue",
    "action",
    "note",
]

REQUIRED_STATION_COLS = {
    "station_id",
    "lat",
    "lon",
    "elevation_m",
    "installed",
    "logger_interval_min",
}

REQUIRED_DATA_COLS = {
    "timestamp_utc",
    "temp_c",
    "rh_pct",
    "pressure_hpa",
    "wind_kmh",
    "wind_dir_deg",
    "rain_mm",
    "ghi_wm2",
}


@dataclass
class Flag:
    station_id: str
    channel: str
    start_utc: str
    end_utc: str
    issue: str
    action: str
    note: str


@dataclass
class StationMeta:
    station_id: str
    lat: float
    lon: float
    elevation_m: float
    installed: datetime
    interval_min: int


@dataclass
class Record:
    line_no: int
    raw_ts: datetime
    utc_ts: datetime
    temp_c: Optional[float]
    rh_pct: Optional[float]
    pressure_hpa: Optional[float]
    wind_kmh: Optional[float]
    wind_dir_deg: Optional[float]
    rain_mm: Optional[float]
    ghi_wm2: Optional[float]


def fmt_ts(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%d %H:%M")


def parse_float(val: str) -> Optional[float]:
    s = val.strip()
    if not s or s.lower() in {"na", "nan", "null", "none"}:
        return None
    try:
        num = float(s)
    except ValueError:
        return None
    return None if math.isnan(num) else num


def std_pressure_hpa(elev_m: float) -> float:
    """Standard atmosphere barometric pressure (hPa) at elevation_m."""
    return 1013.25 * (1.0 - 2.25577e-5 * elev_m) ** 5.25588


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance in meters between two WGS84 coordinates."""
    r = 6_371_000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2.0) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2.0) ** 2
    return 2.0 * r * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))


def solar_elevation_deg(lat: float, lon: float, dt_utc: datetime) -> float:
    """Approximate solar elevation angle (degrees) for a UTC timestamp."""
    doy = dt_utc.timetuple().tm_yday
    hour_utc = dt_utc.hour + dt_utc.minute / 60.0 + dt_utc.second / 3600.0
    gamma = 2.0 * math.pi / 365.0 * (doy - 1 + (hour_utc - 12.0) / 24.0)
    eqtime = 229.18 * (
        0.000075
        + 0.001868 * math.cos(gamma)
        - 0.032077 * math.sin(gamma)
        - 0.014615 * math.cos(2 * gamma)
        - 0.040849 * math.sin(2 * gamma)
    )
    decl = (
        0.006918
        - 0.399912 * math.cos(gamma)
        + 0.070257 * math.sin(gamma)
        - 0.006758 * math.cos(2 * gamma)
        + 0.000907 * math.sin(2 * gamma)
        - 0.002697 * math.cos(3 * gamma)
        + 0.001480 * math.sin(3 * gamma)
    )
    tst = (hour_utc * 60.0 + eqtime + 4.0 * lon) % 1440.0
    ha = math.radians(tst / 4.0 - 180.0)
    lat_r = math.radians(lat)
    cos_z = math.sin(lat_r) * math.sin(decl) + math.cos(lat_r) * math.cos(decl) * math.cos(ha)
    cos_z = max(-1.0, min(1.0, cos_z))
    return 90.0 - math.degrees(math.acos(cos_z))


def parse_nmea_coord(val_str: str, hemi: str) -> Optional[float]:
    if not val_str or not hemi:
        return None
    try:
        val = float(val_str)
    except ValueError:
        return None
    deg = int(val // 100)
    mins = val - deg * 100.0
    dec = deg + mins / 60.0
    if hemi in {"S", "W"}:
        dec = -dec
    return dec


def load_pack_metadata(pack_dir: Path) -> Dict[str, StationMeta]:
    if not pack_dir.exists() or not pack_dir.is_dir():
        raise FileNotFoundError(f"Input folder does not exist or is not a directory: {pack_dir}")

    stations_path = pack_dir / "stations.csv"
    data_dir = pack_dir / "data"
    gps_dir = pack_dir / "gps"

    if not stations_path.is_file():
        raise FileNotFoundError(f"Required file missing: {stations_path}")
    if not data_dir.is_dir():
        raise FileNotFoundError(f"Required directory missing: {data_dir}")
    if not gps_dir.is_dir():
        raise FileNotFoundError(f"Required directory missing: {gps_dir}")

    stations: Dict[str, StationMeta] = {}
    with stations_path.open(newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        if not reader.fieldnames or not REQUIRED_STATION_COLS.issubset(reader.fieldnames):
            raise ValueError(
                f"stations.csv missing required columns: {sorted(REQUIRED_STATION_COLS)}"
            )
        for row in reader:
            sid = row["station_id"].strip()
            if not sid:
                continue
            stations[sid] = StationMeta(
                station_id=sid,
                lat=float(row["lat"]),
                lon=float(row["lon"]),
                elevation_m=float(row["elevation_m"]),
                installed=datetime.strptime(row["installed"].strip(), "%Y-%m-%d"),
                interval_min=int(row["logger_interval_min"]),
            )

    if not stations:
        raise ValueError("stations.csv contains no station rows.")

    for sid in stations:
        csv_path = data_dir / f"{sid}.csv"
        nmea_path = gps_dir / f"{sid}.nmea"
        if not csv_path.is_file():
            raise FileNotFoundError(f"Required station CSV missing: {csv_path}")
        if not nmea_path.is_file():
            raise FileNotFoundError(f"Required station GPS log missing: {nmea_path}")

    return stations


def inspect_gps(
    meta: StationMeta, gps_path: Path
) -> Tuple[List[Flag], List[Tuple[datetime, datetime, datetime, int]]]:
    """Check GPS coordinates, elevation, and logger clock offsets."""
    flags: List[Flag] = []
    rmc_obs: List[Tuple[datetime, int]] = []
    lats: List[float] = []
    lons: List[float] = []
    alts: List[float] = []

    with gps_path.open(encoding="utf-8", errors="replace") as f:
        for line in f:
            line = line.strip()
            if "," not in line:
                continue
            ts_str, nmea = line.split(",", 1)
            try:
                log_ts = datetime.strptime(ts_str.strip(), "%Y-%m-%d %H:%M:%S")
            except ValueError:
                continue

            parts = nmea.split("*")[0].split(",")
            stype = parts[0]

            if stype == "$GPRMC" and len(parts) >= 10:
                time_s, status = parts[1], parts[2]
                lat_s, ns, lon_s, ew = parts[3], parts[4], parts[5], parts[6]
                date_s = parts[9]
                if status == "A" and len(time_s) >= 6 and len(date_s) == 6:
                    try:
                        gps_dt = datetime.strptime(date_s + time_s[:6], "%d%m%y%H%M%S")
                    except ValueError:
                        gps_dt = None
                    if gps_dt is not None:
                        diff_s = round((log_ts - gps_dt).total_seconds())
                        rmc_obs.append((log_ts, diff_s))
                    lat = parse_nmea_coord(lat_s, ns)
                    lon = parse_nmea_coord(lon_s, ew)
                    if lat is not None and lon is not None:
                        lats.append(lat)
                        lons.append(lon)

            elif stype == "$GPGGA" and len(parts) >= 10:
                fix_q = parts[6]
                alt = parse_float(parts[9])
                if fix_q not in {"", "0"} and alt is not None:
                    alts.append(alt)

    if len(lats) >= 10 and len(lons) >= 10:
        med_lat = statistics.median(lats)
        med_lon = statistics.median(lons)
        dist_m = haversine_m(med_lat, med_lon, meta.lat, meta.lon)
        if dist_m > 500.0:
            flags.append(
                Flag(
                    station_id=meta.station_id,
                    channel="metadata",
                    start_utc="N/A",
                    end_utc="N/A",
                    issue="metadata_coord_mismatch",
                    action="correct",
                    note=(
                        f"Update stations.csv coordinates to GPS median ({med_lat:.5f}, {med_lon:.5f}) "
                        f"after confirming site address (differs by {dist_m:.0f} m from stations.csv "
                        f"({meta.lat}, {meta.lon}))"
                    ),
                )
            )

    if len(alts) >= 10:
        med_alt = statistics.median(alts)
        alt_diff = med_alt - meta.elevation_m
        if abs(alt_diff) > 50.0:
            flags.append(
                Flag(
                    station_id=meta.station_id,
                    channel="metadata",
                    start_utc="N/A",
                    end_utc="N/A",
                    issue="metadata_elev_mismatch",
                    action="correct",
                    note=(
                        f"Update stations.csv elevation_m to GPS median {med_alt:.1f} m "
                        f"after verification (differs by {alt_diff:+.1f} m from stations.csv {meta.elevation_m} m)"
                    ),
                )
            )

    shift_segments: List[Tuple[datetime, datetime, datetime, int]] = []
    i = 0
    while i < len(rmc_obs):
        if abs(rmc_obs[i][1]) <= 60:
            i += 1
            continue
        run_start = i
        base_diff = rmc_obs[i][1]
        j = i + 1
        while j < len(rmc_obs) and abs(rmc_obs[j][1]) > 60 and abs(rmc_obs[j][1] - base_diff) <= 120:
            j += 1
        if j - run_start >= 2:
            med_diff = int(round(statistics.median(x[1] for x in rmc_obs[run_start:j])))
            nearest_min = round(med_diff / 60) * 60
            if abs(med_diff - nearest_min) <= 5:
                med_diff = nearest_min
            prev_ok_ts = rmc_obs[run_start - 1][0] if run_start > 0 else datetime.min
            first_bad_ts = rmc_obs[run_start][0]
            last_bad_ts = rmc_obs[j - 1][0]
            shift_segments.append((prev_ok_ts, first_bad_ts, last_bad_ts, med_diff))
            flags.append(
                Flag(
                    station_id=meta.station_id,
                    channel="timestamp_utc",
                    start_utc=fmt_ts(first_bad_ts - timedelta(seconds=med_diff)),
                    end_utc=fmt_ts(last_bad_ts - timedelta(seconds=med_diff)),
                    issue="clock_offset_vs_gps",
                    action="correct",
                    note=(
                        f"logger - GPS_UTC ~{med_diff:+d}s across {j - run_start} "
                        f"valid $GPRMC fixes (GPS logger range {fmt_ts(first_bad_ts)} to {fmt_ts(last_bad_ts)})"
                    ),
                )
            )
        i = j

    return flags, shift_segments


def load_and_align_csv(
    meta: StationMeta,
    csv_path: Path,
    shift_segments: List[Tuple[datetime, datetime, datetime, int]],
    gps_flags: Optional[List[Flag]] = None,
) -> Tuple[List[Record], List[Flag]]:
    """Load station CSV, flag raw duplicates/order issues, and align to UTC in memory."""
    flags: List[Flag] = []
    raw_rows: List[Record] = []

    with csv_path.open(newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        if not reader.fieldnames or not REQUIRED_DATA_COLS.issubset(reader.fieldnames):
            raise ValueError(
                f"{csv_path.name} missing required columns: {sorted(REQUIRED_DATA_COLS)}"
            )
        for line_no, row in enumerate(reader, 2):
            ts_s = row["timestamp_utc"].strip()
            try:
                raw_dt = datetime.strptime(ts_s, "%Y-%m-%d %H:%M")
            except ValueError:
                flags.append(
                    Flag(
                        station_id=meta.station_id,
                        channel="timestamp_utc",
                        start_utc=ts_s or "N/A",
                        end_utc=ts_s or "N/A",
                        issue="invalid_timestamp_format",
                        action="exclude",
                        note=f"Unparseable timestamp at line {line_no}",
                    )
                )
                continue

            raw_rows.append(
                Record(
                    line_no=line_no,
                    raw_ts=raw_dt,
                    utc_ts=raw_dt,
                    temp_c=parse_float(row["temp_c"]),
                    rh_pct=parse_float(row["rh_pct"]),
                    pressure_hpa=parse_float(row["pressure_hpa"]),
                    wind_kmh=parse_float(row["wind_kmh"]),
                    wind_dir_deg=parse_float(row["wind_dir_deg"]),
                    rain_mm=parse_float(row["rain_mm"]),
                    ghi_wm2=parse_float(row["ghi_wm2"]),
                )
            )

    if not raw_rows:
        return [], flags

    row_offsets = [0] * len(raw_rows)
    clock_flags = [fl for fl in (gps_flags or []) if fl.issue == "clock_offset_vs_gps"]
    for seg_i, (prev_ok_ts, first_bad_ts, last_bad_ts, med_diff) in enumerate(shift_segments):
        end_bound = last_bad_ts + timedelta(hours=1)
        prev_bound = (
            prev_ok_ts - timedelta(minutes=meta.interval_min)
            if prev_ok_ts != datetime.min
            else datetime.min
        )
        start_idx = None
        for idx in range(1, len(raw_rows)):
            if raw_rows[idx].raw_ts <= raw_rows[idx - 1].raw_ts:
                if (
                    prev_bound <= raw_rows[idx - 1].raw_ts <= prev_ok_ts + timedelta(hours=1)
                    and first_bad_ts - timedelta(hours=2) <= raw_rows[idx].raw_ts <= first_bad_ts
                ):
                    start_idx = idx
                    break
        shifted_indices: List[int] = []
        if start_idx is not None:
            for idx in range(start_idx, len(raw_rows)):
                if raw_rows[idx].raw_ts <= end_bound:
                    row_offsets[idx] = med_diff
                    shifted_indices.append(idx)
        else:
            for idx, rec in enumerate(raw_rows):
                if first_bad_ts <= rec.raw_ts <= end_bound:
                    row_offsets[idx] = med_diff
                    shifted_indices.append(idx)

        if shifted_indices and seg_i < len(clock_flags):
            s_raw = raw_rows[shifted_indices[0]].raw_ts
            e_raw = raw_rows[shifted_indices[-1]].raw_ts
            clock_flags[seg_i].start_utc = fmt_ts(s_raw - timedelta(seconds=med_diff))
            clock_flags[seg_i].end_utc = fmt_ts(e_raw - timedelta(seconds=med_diff))
            shift_s = -med_diff
            if shift_s % 3600 == 0:
                hrs = abs(shift_s) // 3600
                direction = "forward" if shift_s > 0 else "backward"
                unit = "hour" if hrs == 1 else "hours"
                shift_desc = f"Shift affected logger timestamps {direction} by {hrs} {unit}"
            else:
                direction = "forward" if shift_s > 0 else "backward"
                shift_desc = f"Shift affected logger timestamps {direction} by {abs(shift_s)}s"
            clock_flags[seg_i].note = (
                f"{shift_desc} (logger - GPS_UTC ~{med_diff:+d}s across shifted CSV rows, "
                f"logger {fmt_ts(s_raw)} to {fmt_ts(e_raw)})"
            )

    for rec, off_s in zip(raw_rows, row_offsets):
        if off_s != 0:
            rec.utc_ts = rec.raw_ts - timedelta(seconds=off_s)

    by_utc: Dict[datetime, List[Record]] = defaultdict(list)
    for rec in raw_rows:
        by_utc[rec.utc_ts].append(rec)

    identical_dups: List[datetime] = []
    differing_dups: List[datetime] = []
    for ts, recs in sorted(by_utc.items()):
        if len(recs) > 1:
            sig0 = (
                recs[0].temp_c,
                recs[0].rh_pct,
                recs[0].pressure_hpa,
                recs[0].wind_kmh,
                recs[0].wind_dir_deg,
                recs[0].rain_mm,
                recs[0].ghi_wm2,
            )
            if all(
                (r.temp_c, r.rh_pct, r.pressure_hpa, r.wind_kmh, r.wind_dir_deg, r.rain_mm, r.ghi_wm2)
                == sig0
                for r in recs[1:]
            ):
                identical_dups.append(ts)
            else:
                differing_dups.append(ts)

    step = timedelta(minutes=meta.interval_min)
    for ts_list, issue, action, desc in [
        (identical_dups, "duplicate_timestamps_identical", "correct","deduplicate identical rows, retaining one row per timestamp"),
        (differing_dups, "duplicate_timestamps_differing", "exclude", "conflicting duplicate rows"),
    ]:
        if ts_list:
            for s, e, cnt in group_contiguous_times(ts_list, step):
                flags.append(
                    Flag(
                        station_id=meta.station_id,
                        channel="all",
                        start_utc=fmt_ts(s),
                        end_utc=fmt_ts(e),
                        issue=issue,
                        action=action,
                        note=f"{cnt} {desc}",
                    )
                )

    deduped: List[Record] = [recs[0] for _, recs in sorted(by_utc.items())]
    return deduped, flags


def group_contiguous_times(
    times: List[datetime], step: timedelta
) -> List[Tuple[datetime, datetime, int]]:
    if not times:
        return []
    times = sorted(times)
    spans: List[Tuple[datetime, datetime, int]] = []
    s = p = times[0]
    cnt = 1
    for t in times[1:]:
        if t - p == step:
            p = t
            cnt += 1
        else:
            spans.append((s, p, cnt))
            s = p = t
            cnt = 1
    spans.append((s, p, cnt))
    return spans


def check_single_station(
    meta: StationMeta,
    rows: List[Record],
    global_min: datetime,
    global_max: datetime,
    peer_by_ts: Dict[datetime, List[Tuple[StationMeta, Record]]],
) -> List[Flag]:
    """Run completeness, physical range, sentinel spike, nighttime GHI, and flatline checks."""
    flags: List[Flag] = []
    step = timedelta(minutes=meta.interval_min)

    present = {r.utc_ts for r in rows}
    start_grid = max(global_min, meta.installed)
    missing: List[datetime] = []
    cur = start_grid
    while cur <= global_max:
        if cur not in present:
            missing.append(cur)
        cur += step
    for s, e, cnt in group_contiguous_times(missing, step):
        flags.append(
            Flag(
                station_id=meta.station_id,
                channel="all",
                start_utc=fmt_ts(s),
                end_utc=fmt_ts(e),
                issue="missing_intervals",
                action="exclude",
                note=f"{cnt} missing {meta.interval_min}-min intervals",
            )
        )

    if not rows:
        return flags

    def flag_spans(bad_records: List[Tuple[datetime, float]], channel: str, issue: str, note_prefix: str) -> None:
        if not bad_records:
            return
        val_by_ts = {ts: val for ts, val in bad_records}
        for s, e, cnt in group_contiguous_times([ts for ts, _ in bad_records], step):
            vals = [v for t, v in val_by_ts.items() if s <= t <= e]
            obs = f"{vals[0]:g}" if min(vals) == max(vals) else f"{min(vals):g}..{max(vals):g}"
            flags.append(
                Flag(
                    station_id=meta.station_id,
                    channel=channel,
                    start_utc=fmt_ts(s),
                    end_utc=fmt_ts(e),
                    issue=issue,
                    action="exclude",
                    note=f"{note_prefix}; observed {obs} ({cnt} interval{'s' if cnt > 1 else ''})",
                )
            )

    flag_spans(
        [(r.utc_ts, r.temp_c) for r in rows if r.temp_c is not None and (r.temp_c < -50.0 or r.temp_c > 55.0)],
        "temp_c",
        "out_of_range",
        "temp_c outside [-50, 55] C",
    )
    flag_spans(
        [(r.utc_ts, r.rh_pct) for r in rows if r.rh_pct is not None and r.rh_pct < 0.0],
        "rh_pct",
        "out_of_range",
        "rh_pct < 0%",
    )
    flag_spans(
        [(r.utc_ts, r.pressure_hpa) for r in rows if r.pressure_hpa is not None and (r.pressure_hpa < 500.0 or r.pressure_hpa > 1050.0)],
        "pressure_hpa",
        "out_of_range",
        "pressure_hpa outside [500, 1050] hPa",
    )
    flag_spans(
        [(r.utc_ts, r.wind_kmh) for r in rows if r.wind_kmh is not None and (r.wind_kmh < 0.0 or r.wind_kmh > 200.0)],
        "wind_kmh",
        "out_of_range",
        "wind_kmh outside [0, 200] km/h",
    )
    flag_spans(
        [(r.utc_ts, r.wind_dir_deg) for r in rows if r.wind_dir_deg is not None and (r.wind_dir_deg < 0.0 or r.wind_dir_deg > 360.0)],
        "wind_dir_deg",
        "out_of_range",
        "wind_dir_deg outside [0, 360] deg",
    )
    flag_spans(
        [
            (r.utc_ts, r.rain_mm)
            for r in rows
            if r.rain_mm is not None
            and (r.rain_mm < 0.0 or abs(r.rain_mm / 0.2 - round(r.rain_mm / 0.2)) > 1e-6)
        ],
        "rain_mm",
        "invalid_rain_value",
        "rain_mm negative or not a 0.2 mm multiple",
    )
    flag_spans(
        [(r.utc_ts, r.ghi_wm2) for r in rows if r.ghi_wm2 is not None and (r.ghi_wm2 < 0.0 or r.ghi_wm2 > 1361.0)],
        "ghi_wm2",
        "out_of_range",
        "ghi_wm2 outside [0, 1361] W/m2",
    )

    for i in range(1, len(rows) - 1):
        r0, r1, r2 = rows[i - 1], rows[i], rows[i + 1]
        if (
            r1.utc_ts - r0.utc_ts == step
            and r2.utc_ts - r1.utc_ts == step
            and None not in (r0.temp_c, r1.temp_c, r2.temp_c)
            and -50.0 <= r1.temp_c <= 55.0  # type: ignore[operator]
        ):
            d1 = r1.temp_c - r0.temp_c  # type: ignore[operator]
            d2 = r2.temp_c - r1.temp_c  # type: ignore[operator]
            if abs(d1) >= 20.0 and abs(d2) >= 20.0 and d1 * d2 < 0:
                flags.append(
                    Flag(
                        station_id=meta.station_id,
                        channel="temp_c",
                        start_utc=fmt_ts(r1.utc_ts),
                        end_utc=fmt_ts(r1.utc_ts),
                        issue="temp_spike_sentinel",
                        action="exclude",
                        note=f"Isolated spike {r1.temp_c:.1f} C (neighbors {r0.temp_c:.1f}, {r2.temp_c:.1f} C)",
                    )
                )

    night_ghi = [
        r.utc_ts
        for r in rows
        if r.ghi_wm2 is not None
        and r.ghi_wm2 > 20.0
        and solar_elevation_deg(meta.lat, meta.lon, r.utc_ts) < -5.0
    ]
    for s, e, cnt in group_contiguous_times(night_ghi, step):
        if cnt >= 2:
            flags.append(
                Flag(
                    station_id=meta.station_id,
                    channel="ghi_wm2",
                    start_utc=fmt_ts(s),
                    end_utc=fmt_ts(e),
                    issue="ghi_nighttime_nonzero",
                    action="exclude",
                    note=f"ghi_wm2 > 20 W/m2 while solar elevation < -5 deg ({cnt} intervals)",
                )
            )

    for chan, min_steps in [("temp_c", 18), ("pressure_hpa", 18)]:
        i = 0
        while i < len(rows):
            val = getattr(rows[i], chan)
            if val is None:
                i += 1
                continue
            j = i + 1
            while j < len(rows) and getattr(rows[j], chan) == val and rows[j].utc_ts - rows[j - 1].utc_ts == step:
                j += 1
            if j - i >= min_steps:
                flags.append(
                    Flag(
                        station_id=meta.station_id,
                        channel=chan,
                        start_utc=fmt_ts(rows[i].utc_ts),
                        end_utc=fmt_ts(rows[j - 1].utc_ts),
                        issue="flatline_sensor",
                        action="exclude",
                        note=f"{chan} stuck at {val} for {j - i} consecutive intervals",
                    )
                )
            i = j

    i = 0
    while i < len(rows):
        val = rows[i].wind_kmh
        if val is None:
            i += 1
            continue
        j = i + 1
        while j < len(rows) and rows[j].wind_kmh == val and rows[j].utc_ts - rows[j - 1].utc_ts == step:
            j += 1
        run_len = j - i
        if val > 0.0 and run_len >= 12:
            flags.append(
                Flag(
                    station_id=meta.station_id,
                    channel="wind_kmh",
                    start_utc=fmt_ts(rows[i].utc_ts),
                    end_utc=fmt_ts(rows[j - 1].utc_ts),
                    issue="flatline_sensor",
                    action="exclude",
                    note=f"wind_kmh stuck at {val} km/h for {run_len} intervals",
                )
            )
        elif val == 0.0 and run_len >= 36:
            peer_winds = [
                pr.wind_kmh
                for r in rows[i:j]
                for pm, pr in peer_by_ts.get(r.utc_ts, [])
                if pm.station_id != meta.station_id and pr.wind_kmh is not None
            ]
            if peer_winds and statistics.median(peer_winds) > 5.0:
                flags.append(
                    Flag(
                        station_id=meta.station_id,
                        channel="wind_kmh",
                        start_utc=fmt_ts(rows[i].utc_ts),
                        end_utc=fmt_ts(rows[j - 1].utc_ts),
                        issue="flatline_zero_wind",
                        action="exclude",
                        note=f"wind_kmh = 0.0 for {run_len} intervals while peer median > 5 km/h",
                    )
                )
        i = j

    i = 0
    while i < len(rows):
        wdir = rows[i].wind_dir_deg
        wspd = rows[i].wind_kmh
        if wdir is None or wspd is None or wspd <= 2.0:
            i += 1
            continue
        j = i + 1
        while (
            j < len(rows)
            and rows[j].wind_dir_deg == wdir
            and rows[j].wind_kmh is not None
            and rows[j].wind_kmh > 2.0
            and rows[j].utc_ts - rows[j - 1].utc_ts == step
        ):
            j += 1
        if j - i >= 18:
            flags.append(
                Flag(
                    station_id=meta.station_id,
                    channel="wind_dir_deg",
                    start_utc=fmt_ts(rows[i].utc_ts),
                    end_utc=fmt_ts(rows[j - 1].utc_ts),
                    issue="flatline_sensor",
                    action="exclude",
                    note=f"wind_dir_deg stuck at {wdir} deg for {j - i} intervals while wind > 2 km/h",
                )
            )
        i = j

    rh_bad_idx = set()
    i = 0
    while i < len(rows):
        rh = rows[i].rh_pct
        if rh is not None and rh > 100.0:
            j = i + 1
            while j < len(rows) and rows[j].rh_pct is not None and rows[j].rh_pct >= 100.0:
                j += 1
            start_i = i
            while start_i > 0 and rows[start_i - 1].rh_pct == 100.0 and rows[start_i].utc_ts - rows[start_i - 1].utc_ts == step:
                start_i -= 1
            for k in range(start_i, j):
                rh_bad_idx.add(k)
            i = j
        else:
            i += 1

    i = 0
    while i < len(rows):
        if rows[i].rh_pct is not None and rows[i].rh_pct >= 99.5:
            j = i + 1
            while j < len(rows) and rows[j].rh_pct is not None and rows[j].rh_pct >= 99.5 and rows[j].utc_ts - rows[j - 1].utc_ts == step:
                j += 1
            if j - i >= 12:
                dry_sun = 0
                for r in rows[i:j]:
                    if r.ghi_wm2 is not None and r.ghi_wm2 > 300.0:
                        prh = [
                            pr.rh_pct
                            for pm, pr in peer_by_ts.get(r.utc_ts, [])
                            if pm.station_id != meta.station_id and pr.rh_pct is not None
                        ]
                        if prh and statistics.median(prh) < 75.0:
                            dry_sun += 1
                if dry_sun >= 3:
                    for k in range(i, j):
                        rh_bad_idx.add(k)
            i = j
        else:
            i += 1

    if rh_bad_idx:
        # Bridge short (<= 2 step) dips >= 98% between saturated runs
        sorted_bad = sorted(rh_bad_idx)
        for idx_b in range(len(sorted_bad) - 1):
            a, b = sorted_bad[idx_b], sorted_bad[idx_b + 1]
            if 1 < b - a <= 3 and rows[b].utc_ts - rows[a].utc_ts <= step * 3:
                if all(rows[k].rh_pct is not None and rows[k].rh_pct >= 98.0 for k in range(a + 1, b)):
                    for k in range(a + 1, b):
                        rh_bad_idx.add(k)
        bad_times = [rows[k].utc_ts for k in sorted(rh_bad_idx)]
        for s, e, cnt in group_contiguous_times(bad_times, step):
            vals = [r.rh_pct for r in rows if s <= r.utc_ts <= e and r.rh_pct is not None]
            flags.append(
                Flag(
                    station_id=meta.station_id,
                    channel="rh_pct",
                    start_utc=fmt_ts(s),
                    end_utc=fmt_ts(e),
                    issue="rh_stuck_saturated",
                    action="exclude",
                    note=f"rh_pct saturated/out-of-range ({min(vals):.0f}-{max(vals):.0f}%, {cnt} intervals)",
                )
            )

    return flags


def check_cross_station(
    stations: Dict[str, StationMeta],
    all_rows: Dict[str, List[Record]],
    peer_by_ts: Dict[datetime, List[Tuple[StationMeta, Record]]],
) -> List[Flag]:
    """Run peer-referenced checks for pressure, wind scaling, daytime temp drift, and rain."""
    flags: List[Flag] = []
    if len(stations) < 3:
        return flags

    all_dates = sorted({r.utc_ts.date() for rows in all_rows.values() for r in rows})

    for sid, meta in sorted(stations.items()):
        rows = all_rows[sid]
        if not rows:
            continue
        step = timedelta(minutes=meta.interval_min)
        row_by_ts = {r.utc_ts: r for r in rows}

        p_res: List[Tuple[datetime, float, float]] = []
        for r in rows:
            if r.pressure_hpa is None:
                continue
            peers = [
                pr.pressure_hpa - std_pressure_hpa(pm.elevation_m)
                for pm, pr in peer_by_ts.get(r.utc_ts, [])
                if pm.station_id != sid and pr.pressure_hpa is not None
            ]
            if len(peers) >= 2:
                peer_med = statistics.median(peers)
                res = (r.pressure_hpa - std_pressure_hpa(meta.elevation_m)) - peer_med
                p_res.append((r.utc_ts, res, peer_med))

        step_found = False
        idx = 1
        while idx < len(p_res):
            t0, r0, pm0 = p_res[idx - 1]
            t1, r1, pm1 = p_res[idx]
            if t1 - t0 == step and abs(r1 - r0) >= 3.0 and abs(pm1 - pm0) < 1.0:
                pre_vals = [x[1] for x in p_res if t1 - timedelta(hours=24) <= x[0] < t1]
                post_vals = [x[1] for x in p_res if t1 <= x[0] <= t1 + timedelta(hours=24)]
                if len(pre_vals) >= 12 and len(post_vals) >= 12:
                    pre_m = statistics.median(pre_vals)
                    post_m = statistics.median(post_vals)
                    if abs(post_m - pre_m) >= 2.5:
                        step_found = True
                        flags.append(
                            Flag(
                                station_id=sid,
                                channel="pressure_hpa",
                                start_utc=fmt_ts(t1),
                                end_utc=fmt_ts(p_res[-1][0]),
                                issue="pressure_step_offset",
                                action="exclude",
                                note=(
                                    f"Step jump of {r1 - r0:+.1f} hPa vs peers (24h residual "
                                    f"{pre_m:+.2f} -> {post_m:+.2f} hPa); uncalibrated offset"
                                ),
                            )
                        )
                        break
            idx += 1

        if not step_found and p_res:
            med_res = statistics.median(x[1] for x in p_res)
            if abs(med_res) >= 5.0:
                flags.append(
                    Flag(
                        station_id=sid,
                        channel="pressure_hpa",
                        start_utc=fmt_ts(p_res[0][0]),
                        end_utc=fmt_ts(p_res[-1][0]),
                        issue="pressure_baseline_mismatch",
                        action="exclude",
                        note=f"Elevation-adjusted pressure residual median {med_res:+.2f} hPa vs peers; uncalibrated",
                    )
                )

        daily_ratios: List[Tuple[datetime, List[float]]] = []
        for d in all_dates:
            ratios: List[float] = []
            for r in rows:
                if r.utc_ts.date() != d or r.wind_kmh is None:
                    continue
                pw = [
                    pr.wind_kmh
                    for pm, pr in peer_by_ts.get(r.utc_ts, [])
                    if pm.station_id != sid and pr.wind_kmh is not None
                ]
                if len(pw) >= 2:
                    pm_w = statistics.median(pw)
                    if pm_w >= 5.0:
                        ratios.append(r.wind_kmh / pm_w)
            if len(ratios) >= 12:
                daily_ratios.append((datetime(d.year, d.month, d.day), ratios))

        if len(daily_ratios) >= 6:
            best_score = 0.0
            best_split: Optional[Tuple[int, float, float]] = None
            for k in range(3, len(daily_ratios) - 2):
                pre_r = [v for _, lst in daily_ratios[:k] for v in lst]
                post_r = [v for _, lst in daily_ratios[k:] for v in lst]
                if not pre_r or not post_r:
                    continue
                m_pre = statistics.median(pre_r)
                m_post = statistics.median(post_r)
                if m_pre > 0 and m_post > 0:
                    fold = max(m_post / m_pre, m_pre / m_post)
                    if fold >= 2.0:
                        score = abs(math.log2(m_post / m_pre))
                        if score > best_score:
                            best_score = score
                            best_split = (k, m_pre, m_post)
            if best_split is not None:
                k, m_pre, m_post = best_split
                split_day = daily_ratios[k][0]
                window_start = split_day - timedelta(hours=12)
                window_end = split_day + timedelta(hours=24)
                exact_start = split_day
                mid_thresh = math.sqrt(m_pre * m_post)
                cand = [
                    (r.utc_ts, r.wind_kmh / statistics.median(pw))
                    for r in rows
                    if window_start <= r.utc_ts <= window_end
                    and r.wind_kmh is not None
                    for pw in [[
                        pr.wind_kmh
                        for pm, pr in peer_by_ts.get(r.utc_ts, [])
                        if pm.station_id != sid and pr.wind_kmh is not None
                    ]]
                    if len(pw) >= 2 and statistics.median(pw) >= 5.0
                ]
                for idx_c in range(len(cand) - 3):
                    tail = [c[1] for c in cand[idx_c : idx_c + 4]]
                    if (
                        m_post < m_pre and cand[idx_c][1] <= mid_thresh and statistics.median(tail) <= mid_thresh
                    ) or (
                        m_post > m_pre and cand[idx_c][1] >= mid_thresh and statistics.median(tail) >= mid_thresh
                    ):
                        exact_start = cand[idx_c][0]
                        break
                flags.append(
                    Flag(
                        station_id=sid,
                        channel="wind_kmh",
                        start_utc=fmt_ts(exact_start),
                        end_utc=fmt_ts(rows[-1].utc_ts),
                        issue="wind_scale_shift",
                        action="exclude",
                        note=(
                            f"Wind ratio vs peers (>=5 km/h) shifted {m_pre:.3f} -> "
                            f"{m_post:.3f} ({m_post / m_pre:.2f}x); replacement calibration unknown"
                        ),
                    )
                )

        daily_day_t: Dict[datetime, float] = {}
        daily_night_t: Dict[datetime, float] = {}
        for d in all_dates:
            day_res: List[float] = []
            night_res: List[float] = []
            for r in rows:
                if r.utc_ts.date() != d or r.temp_c is None:
                    continue
                pt = [
                    pr.temp_c - 0.0065 * (meta.elevation_m - pm.elevation_m)
                    for pm, pr in peer_by_ts.get(r.utc_ts, [])
                    if pm.station_id != sid and pr.temp_c is not None
                ]
                if len(pt) < 2:
                    continue
                res = r.temp_c - statistics.median(pt)
                if r.ghi_wm2 is not None and r.ghi_wm2 > 500.0:
                    day_res.append(res)
                elif solar_elevation_deg(meta.lat, meta.lon, r.utc_ts) < 0.0:
                    night_res.append(res)
            dt_day = datetime(d.year, d.month, d.day)
            if len(day_res) >= 6 and len(night_res) >= 6:
                daily_day_t[dt_day] = statistics.median(day_res)
                daily_night_t[dt_day] = statistics.median(night_res)

        common_days = sorted(daily_day_t.keys())
        if len(common_days) >= 10:
            best_sse = float("inf")
            best_t_split: Optional[Tuple[int, float, float, float, float]] = None
            for k in range(5, len(common_days) - 4):
                pre_vals = [daily_day_t[x] for x in common_days[:k]]
                post_vals = [daily_day_t[x] for x in common_days[k:]]
                m_pre_t = statistics.mean(pre_vals)
                m_post_t = statistics.mean(post_vals)
                sse = sum((v - m_pre_t) ** 2 for v in pre_vals) + sum((v - m_post_t) ** 2 for v in post_vals)
                d_pre = statistics.median(pre_vals)
                d_post = statistics.median(post_vals)
                n_pre = statistics.median(daily_night_t[x] for x in common_days[:k])
                n_post = statistics.median(daily_night_t[x] for x in common_days[k:])
                if abs(n_post - n_pre) < 1.0 and abs(d_post - d_pre) >= 2.0 and sse < best_sse:
                    best_sse = sse
                    best_t_split = (k, d_pre, d_post, n_pre, n_post)
            if best_t_split is not None:
                k, d_pre, d_post, n_pre, n_post = best_t_split
                flags.append(
                    Flag(
                        station_id=sid,
                        channel="temp_c",
                        start_utc=fmt_ts(common_days[k]),
                        end_utc=fmt_ts(rows[-1].utc_ts),
                        issue="temp_daytime_drift",
                        action="keep",
                        note=(
                            f"Sunny daytime (GHI>500) readings show a possible warm bias after "
                            f"{fmt_ts(common_days[k])[:10]} ({d_pre:+.2f} -> {d_post:+.2f} C) while "
                            f"nighttime stayed consistent ({n_pre:+.2f} -> {n_post:+.2f} C); "
                            f"treat sunny daytime readings cautiously"
                        ),
                    )
                )

        dry_spikes: List[datetime] = []
        for r in rows:
            if r.rain_mm is not None and r.rain_mm >= 5.0:
                if r.rh_pct is not None and r.rh_pct < 75.0:
                    sunny = r.ghi_wm2 is not None and r.ghi_wm2 > 200.0
                    peer_rain_near = any(
                        pr.rain_mm is not None and pr.rain_mm > 0.0
                        for offset_min in range(-180, 181, meta.interval_min)
                        for pm, pr in peer_by_ts.get(r.utc_ts + timedelta(minutes=offset_min), [])
                        if pm.station_id != sid
                    )
                    if sunny or not peer_rain_near:
                        dry_spikes.append(r.utc_ts)
        dry_spike_times = sorted(dry_spikes)
        for s, e, cnt in group_contiguous_times(dry_spikes, step):
            tot = sum(
                row_by_ts[t].rain_mm or 0.0
                for t in dry_spikes
                if s <= t <= e
            )
            flags.append(
                Flag(
                    station_id=sid,
                    channel="rain_mm",
                    start_utc=fmt_ts(s),
                    end_utc=fmt_ts(e),
                    issue="rain_dry_spike",
                    action="exclude",
                    note=f"{tot:.1f} mm across {cnt} intervals while RH < 75% (likely spurious/cleaning tips)",
                )
            )

        # 5. Suspected clogged rain gauge (0.0 mm across 48h network-wide wet events with mean T > 2 C)
        clog_days: List[datetime] = []
        for i_d in range(len(all_dates) - 1):
            d0, d1 = all_dates[i_d], all_dates[i_d + 1]
            win_days = {d0, d1}
            peer_totals: List[float] = []
            for p_sid, p_rows in all_rows.items():
                if p_sid == sid:
                    continue
                vals = [pr.rain_mm for pr in p_rows if pr.utc_ts.date() in win_days and pr.rain_mm is not None]
                if vals:
                    peer_totals.append(sum(vals))
            if len(peer_totals) >= 2:
                wet_peers = sum(1 for v in peer_totals if v >= 2.0)
                if wet_peers / len(peer_totals) >= 0.75 and statistics.median(peer_totals) >= 10.0:
                    st_rains = [r.rain_mm for r in rows if r.utc_ts.date() in win_days and r.rain_mm is not None]
                    st_temps = [r.temp_c for r in rows if r.utc_ts.date() in win_days and r.temp_c is not None]
                    if st_rains and sum(st_rains) == 0.0 and st_temps and statistics.mean(st_temps) > 2.0:
                        for d_cand in (d0, d1):
                            day_peer_totals = [
                                sum(pr.rain_mm for pr in p_rows if pr.utc_ts.date() == d_cand and pr.rain_mm is not None)
                                for p_sid, p_rows in all_rows.items()
                                if p_sid != sid
                            ]
                            if day_peer_totals and statistics.median(day_peer_totals) >= 1.0:
                                clog_days.append(datetime(d_cand.year, d_cand.month, d_cand.day))

        unique_clog = sorted(set(clog_days))
        for s, e, _ in group_contiguous_times(unique_clog, timedelta(days=1)):
            span_end = min(e + timedelta(hours=23, minutes=60 - meta.interval_min), rows[-1].utc_ts)
            # Extend forward day-by-day while station stays 0.0 mm and >=50% of peers record rain
            # before any subsequent dry cleaning spike or non-zero rain tip
            next_spike = min((t for t in dry_spike_times if t > span_end), default=None)
            cur_day = (e + timedelta(days=1)).date()
            while cur_day <= all_dates[-1]:
                day_rows = [
                    r for r in rows
                    if r.utc_ts.date() == cur_day and (next_spike is None or r.utc_ts < next_spike)
                ]
                if not day_rows:
                    break
                st_rains = [r.rain_mm for r in day_rows if r.rain_mm is not None]
                st_temps = [r.temp_c for r in day_rows if r.temp_c is not None]
                if not st_rains or sum(st_rains) > 0.0 or not st_temps:
                    break
                is_spike_day = next_spike is not None and next_spike.date() == cur_day
                if not is_spike_day and statistics.mean(st_temps) <= 2.0:
                    break
                day_peer_rainers = 0
                day_peer_cnt = 0
                for p_sid, p_rows in all_rows.items():
                    if p_sid == sid:
                        continue
                    pr_vals = [
                        pr.rain_mm for pr in p_rows
                        if pr.utc_ts.date() == cur_day
                        and (next_spike is None or pr.utc_ts < next_spike)
                        and pr.rain_mm is not None
                    ]
                    if pr_vals:
                        day_peer_cnt += 1
                        if sum(pr_vals) >= 0.4:
                            day_peer_rainers += 1
                if day_peer_cnt < 2 or day_peer_rainers / day_peer_cnt < 0.5:
                    break

                if is_spike_day:
                    # Extend only through the last humid interval (>2 C mean) with >=2 peers raining within +-30 min
                    last_supported: Optional[datetime] = None
                    for r in day_rows:
                        if r.rh_pct is not None and r.rh_pct >= 60.0:
                            near_rain_peers = {
                                pm.station_id
                                for off in range(-30, 31, meta.interval_min)
                                for pm, pr in peer_by_ts.get(r.utc_ts + timedelta(minutes=off), [])
                                if pm.station_id != sid and pr.rain_mm is not None and pr.rain_mm > 0.0
                            }
                            if len(near_rain_peers) >= 2:
                                last_supported = r.utc_ts
                    if last_supported is not None:
                        sub_temps = [r.temp_c for r in day_rows if r.utc_ts <= last_supported and r.temp_c is not None]
                        if sub_temps and statistics.mean(sub_temps) > 2.0:
                            span_end = last_supported
                    break

                span_end = day_rows[-1].utc_ts
                cur_day = cur_day + timedelta(days=1)

            flags.append(
                Flag(
                    station_id=sid,
                    channel="rain_mm",
                    start_utc=fmt_ts(s),
                    end_utc=fmt_ts(span_end),
                    issue="rain_clog_suspected",
                    action="exclude",
                    note=(
                        f"0.0 mm from {fmt_ts(s)} to {fmt_ts(span_end)} while peers recorded "
                        f"widespread rain (mean T > 2 C)"
                    ),
                )
            )

    return flags


def run_checker(pack_dir: Path) -> List[Flag]:
    stations = load_pack_metadata(pack_dir)
    all_flags: List[Flag] = []
    all_rows: Dict[str, List[Record]] = {}

    for sid, meta in sorted(stations.items()):
        gps_flags, shift_segments = inspect_gps(meta, pack_dir / "gps" / f"{sid}.nmea")
        rows, csv_flags = load_and_align_csv(meta, pack_dir / "data" / f"{sid}.csv", shift_segments, gps_flags)
        all_flags.extend(gps_flags)
        all_flags.extend(csv_flags)
        all_rows[sid] = rows

    all_times = [r.utc_ts for rows in all_rows.values() for r in rows]
    if not all_times:
        return all_flags

    global_min, global_max = min(all_times), max(all_times)
    peer_by_ts: Dict[datetime, List[Tuple[StationMeta, Record]]] = defaultdict(list)
    for sid, rows in all_rows.items():
        meta = stations[sid]
        for r in rows:
            peer_by_ts[r.utc_ts].append((meta, r))

    for sid, meta in sorted(stations.items()):
        all_flags.extend(check_single_station(meta, all_rows[sid], global_min, global_max, peer_by_ts))

    all_flags.extend(check_cross_station(stations, all_rows, peer_by_ts))
    all_flags.sort(key=lambda fl: (fl.station_id, fl.start_utc, fl.channel, fl.issue))
    return all_flags


VALID_ACTIONS = {"exclude", "correct", "keep"}


def write_flags(flags: List[Flag], out_path: Path) -> None:
    with out_path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(FLAG_COLUMNS)
        for fl in flags:
            if fl.action not in VALID_ACTIONS:
                raise ValueError(f"Invalid action {fl.action!r} for {fl.station_id} {fl.issue}")
            writer.writerow(
                [fl.station_id, fl.channel, fl.start_utc, fl.end_utc, fl.issue, fl.action, fl.note]
            )


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Check a Ridgeline weather-station data pack and write flags.csv in the current directory."
    )
    parser.add_argument("pack_dir", type=Path, help="Path to the extracted data-pack folder")
    args = parser.parse_args(argv)

    try:
        flags = run_checker(args.pack_dir)
    except (FileNotFoundError, ValueError, OSError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    out_path = Path.cwd() / "flags.csv"
    write_flags(flags, out_path)
    print(f"Wrote {len(flags)} flag(s) to {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
