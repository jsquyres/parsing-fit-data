#!/usr/bin/env python3
"""Extract individual downhill runs from Garmin FIT files.

Reads one or more FIT files from a lift-served mountain bike session,
detects downhill runs using speed and elevation heuristics, and writes
each run as a standalone FIT activity file. Optionally slices Goodnight
suspension telemetry data for each run.

Usage:
    python extract_runs.py data/trestle-hard-mapping/Garmin/*.fit
    python extract_runs.py *.fit --sensor-json sensors/Goodnight.json --output-dir ./runs/
"""

import argparse
import bisect
import csv
import json
import math
import os
import sys

from garmin_fit_sdk import Decoder, Stream

from fit_binary import (
    FIT_EPOCH_OFFSET,
    MESG_DEVICE_INFO,
    encode_activity_file,
    fit_timestamp_to_datetime,
    parse_fit_file,
)


def read_fit_records(fit_paths):
    """Read and merge record messages from one or more FIT files.

    Returns:
        all_records: sorted list of record dicts with raw FIT timestamp values
        file_id: file ID metadata from the first file
        device_infos_raw: raw device info bytes from the first file
        all_jumps: sorted list of jump message dicts
        session_meta: aggregated session-level metadata for proportional fields
    """
    all_records = []
    all_jumps = []
    file_id = None
    device_infos_raw = []

    # Session-level fields to aggregate across files
    total_calories_sum = 0
    metabolic_calories_sum = 0
    first_session = None

    for path in sorted(fit_paths):
        stream = Stream.from_file(path)
        decoder = Decoder(stream)
        messages, errors = decoder.read(
            apply_scale_and_offset=True,
            convert_datetimes_to_dates=False,
            convert_types_to_strings=False,
            expand_sub_fields=True,
            expand_components=True,
        )

        if errors:
            print(f"Warning: errors decoding {path}: {errors}", file=sys.stderr)

        records = messages.get('record_mesgs', [])
        all_records.extend(records)

        jumps = messages.get('jump_mesgs', [])
        all_jumps.extend(jumps)

        # Aggregate session metadata
        for sess in messages.get('session_mesgs', []):
            total_calories_sum += sess.get('total_calories', 0) or 0
            metabolic_calories_sum += sess.get('metabolic_calories', 0) or 0
            if first_session is None:
                first_session = sess

        # Capture metadata from first file
        if file_id is None:
            fid_list = messages.get('file_id_mesgs', [])
            if fid_list:
                file_id = fid_list[0]

        # Collect device info raw bytes from first file only
        if not device_infos_raw:
            with open(path, 'rb') as f:
                raw_data = f.read()
            fit = parse_fit_file(raw_data)
            for rec in fit.records:
                if rec.global_mesg_num == MESG_DEVICE_INFO:
                    device_infos_raw.append(
                        (bytearray(rec.definition.raw_bytes),
                         bytearray(rec.raw_bytes))
                    )

    all_records.sort(key=lambda r: r['timestamp'])
    all_jumps.sort(key=lambda j: j['timestamp'])

    session_meta = {
        'total_calories': total_calories_sum,
        'metabolic_calories': metabolic_calories_sum,
        'total_training_effect': 0,
        'total_anaerobic_training_effect': 0,
        'training_load_peak': 0,
        'sport_profile_name': '',
    }
    if first_session:
        session_meta['total_training_effect'] = (
            first_session.get('total_training_effect', 0) or 0)
        session_meta['total_anaerobic_training_effect'] = (
            first_session.get('total_anaerobic_training_effect', 0) or 0)
        session_meta['training_load_peak'] = (
            first_session.get('training_load_peak', 0) or 0)
        session_meta['sport_profile_name'] = (
            first_session.get('sport_profile_name', '') or '')

    return all_records, file_id, device_infos_raw, all_jumps, session_meta


def rolling_average(values, window=5):
    """Compute a centered rolling average."""
    result = []
    half = window // 2
    n = len(values)
    for i in range(n):
        start = max(0, i - half)
        end = min(n, i + half + 1)
        result.append(sum(values[start:end]) / (end - start))
    return result


def detect_runs(records, min_run_speed=15.0, min_elevation_drop=100.0,
                min_run_duration=60.0, gap_tolerance=30.0,
                verbose=False):
    """Detect downhill runs in a time-sorted list of record messages.

    Returns a list of (start_idx, end_idx) tuples into the records list.
    """
    if not records:
        return []

    # Extract time series
    timestamps = [r['timestamp'] for r in records]
    speeds = [r.get('enhanced_speed', r.get('speed', 0)) or 0 for r in records]
    elevations = [r.get('enhanced_altitude', r.get('altitude', 0)) or 0 for r in records]

    # Convert speeds to km/h
    speeds_kmh = [s * 3.6 for s in speeds]

    # Smooth speed and elevation
    smooth_speed = rolling_average(speeds_kmh, window=7)
    smooth_elev = rolling_average(elevations, window=7)

    n = len(records)

    # Classify each point
    # "descending": fast speed AND elevation generally decreasing
    # We use a lookahead/lookback to determine elevation trend
    is_descending = [False] * n
    for i in range(n):
        if smooth_speed[i] < min_run_speed:
            continue
        # Check elevation trend: compare to nearby points
        lookback = max(0, i - 10)
        lookahead = min(n - 1, i + 10)
        elev_change = smooth_elev[lookahead] - smooth_elev[lookback]
        if elev_change < 0:  # elevation is dropping
            is_descending[i] = True

    # Find contiguous descending segments (allowing gaps)
    segments = []
    in_segment = False
    seg_start = 0
    last_desc_idx = 0

    for i in range(n):
        if is_descending[i]:
            if not in_segment:
                seg_start = i
                in_segment = True
            last_desc_idx = i
        elif in_segment:
            # Check if gap is too long
            gap = timestamps[i] - timestamps[last_desc_idx]
            if gap > gap_tolerance:
                segments.append((seg_start, last_desc_idx))
                in_segment = False

    if in_segment:
        segments.append((seg_start, last_desc_idx))

    # Filter segments by elevation drop and duration
    runs = []
    for start_idx, end_idx in segments:
        # Compute max elevation in the segment and min elevation
        seg_elevs = elevations[start_idx:end_idx + 1]
        max_elev = max(seg_elevs)
        min_elev = min(seg_elevs)
        elev_drop = max_elev - min_elev

        duration = timestamps[end_idx] - timestamps[start_idx]

        if elev_drop < min_elevation_drop:
            if verbose:
                t0 = fit_timestamp_to_datetime(timestamps[start_idx])
                print(f"  Skipping segment at {t0}: "
                      f"elev drop {elev_drop:.0f}m < {min_elevation_drop}m")
            continue

        if duration < min_run_duration:
            if verbose:
                t0 = fit_timestamp_to_datetime(timestamps[start_idx])
                print(f"  Skipping segment at {t0}: "
                      f"duration {duration:.0f}s < {min_run_duration}s")
            continue

        # Extend start backwards to include pause at top
        ext_start = start_idx
        while ext_start > 0:
            prev = ext_start - 1
            gap = timestamps[ext_start] - timestamps[prev]
            if gap > 10:  # more than 10 seconds gap
                break
            if speeds_kmh[prev] < 3.0:  # paused/slow
                ext_start = prev
            else:
                break
            # Don't extend more than 60 seconds back
            if timestamps[start_idx] - timestamps[ext_start] > 60:
                break

        # Extend end forward to include slowdown at bottom
        ext_end = end_idx
        while ext_end < n - 1:
            nxt = ext_end + 1
            gap = timestamps[nxt] - timestamps[ext_end]
            if gap > 10:
                break
            if speeds_kmh[nxt] < min_run_speed and speeds_kmh[nxt] > 0:
                ext_end = nxt
            else:
                break
            # Don't extend more than 30 seconds forward
            if timestamps[ext_end] - timestamps[end_idx] > 30:
                break

        runs.append((ext_start, ext_end))

        if verbose:
            t0 = fit_timestamp_to_datetime(timestamps[ext_start])
            t1 = fit_timestamp_to_datetime(timestamps[ext_end])
            dur = timestamps[ext_end] - timestamps[ext_start]
            print(f"  Run: {t0.strftime('%H:%M:%S')} - {t1.strftime('%H:%M:%S')} "
                  f"({dur:.0f}s, drop={elev_drop:.0f}m, "
                  f"max_speed={max(speeds_kmh[start_idx:end_idx+1]):.1f}km/h)")

    return runs


def compute_moving_time(records):
    """Compute moving time: sum of inter-record intervals where speed > 0."""
    moving = 0.0
    for i in range(1, len(records)):
        spd = records[i].get('enhanced_speed', records[i].get('speed', 0)) or 0
        if spd > 0:
            moving += records[i]['timestamp'] - records[i - 1]['timestamp']
    return moving


def compute_summary_stats(run_records):
    """Compute lap/session summary statistics for a run."""
    timestamps = [r['timestamp'] for r in run_records]
    speeds = [r.get('enhanced_speed', r.get('speed', 0)) or 0 for r in run_records]
    elevations = [r.get('enhanced_altitude', r.get('altitude', 0)) or 0
                  for r in run_records]
    heart_rates = [r.get('heart_rate', None) for r in run_records]
    heart_rates = [h for h in heart_rates if h is not None and h != 0xFF]
    distances = [r.get('distance', 0) or 0 for r in run_records]

    start_time = timestamps[0]
    end_time = timestamps[-1]
    elapsed = end_time - start_time
    elapsed_ms = int(elapsed * 1000)

    # Distance
    total_dist_m = 0
    if distances[-1] > distances[0]:
        total_dist_m = distances[-1] - distances[0]
    else:
        # Compute from GPS positions
        for i in range(1, len(run_records)):
            r0 = run_records[i - 1]
            r1 = run_records[i]
            dt = timestamps[i] - timestamps[i - 1]
            spd = (speeds[i] + speeds[i - 1]) / 2
            total_dist_m += spd * dt
    total_dist_scaled = int(total_dist_m * 100)

    # Ascent/descent
    total_ascent = 0
    total_descent = 0
    for i in range(1, len(elevations)):
        diff = elevations[i] - elevations[i - 1]
        if diff > 0:
            total_ascent += diff
        else:
            total_descent += abs(diff)

    # Speed (scaled: m/s * 1000 for uint16 fields)
    valid_speeds = [s for s in speeds if s > 0]
    avg_speed = sum(valid_speeds) / len(valid_speeds) if valid_speeds else 0
    max_speed = max(speeds) if speeds else 0
    avg_speed_scaled = min(int(avg_speed * 1000), 65535)
    max_speed_scaled = min(int(max_speed * 1000), 65535)

    # Enhanced speed (uint32, no clamping needed)
    enhanced_avg_speed = int(avg_speed * 1000)
    enhanced_max_speed = int(max_speed * 1000)

    # Heart rate
    avg_hr = int(sum(heart_rates) / len(heart_rates)) if heart_rates else 0xFF
    max_hr = max(heart_rates) if heart_rates else 0xFF

    # Positions
    lats = [r.get('position_lat', None) for r in run_records]
    lons = [r.get('position_long', None) for r in run_records]
    lats = [l for l in lats if l is not None and l != 0x7FFFFFFF]
    lons = [l for l in lons if l is not None and l != 0x7FFFFFFF]

    start_lat = lats[0] if lats else 0x7FFFFFFF
    start_lon = lons[0] if lons else 0x7FFFFFFF
    end_lat = lats[-1] if lats else 0x7FFFFFFF
    end_lon = lons[-1] if lons else 0x7FFFFFFF
    nec_lat = max(lats) if lats else 0x7FFFFFFF
    nec_lon = max(lons) if lons else 0x7FFFFFFF
    swc_lat = min(lats) if lats else 0x7FFFFFFF
    swc_lon = min(lons) if lons else 0x7FFFFFFF

    # Temperature stats (excluding 0x7F / 127 invalid marker)
    temps = [r.get('temperature', None) for r in run_records]
    valid_temps = [t for t in temps if t is not None and t != 0x7F]
    avg_temp = int(round(sum(valid_temps) / len(valid_temps))) if valid_temps else 0x7F
    max_temp = max(valid_temps) if valid_temps else 0x7F
    min_temp = min(valid_temps) if valid_temps else 0x7F

    # Grit (sum) and flow (mean of non-zero)
    grits = [r.get('grit', None) for r in run_records]
    valid_grits = [g for g in grits if g is not None and not math.isnan(g)]
    total_grit = sum(valid_grits) if valid_grits else 0.0

    flows = [r.get('flow', None) for r in run_records]
    valid_flows = [f for f in flows if f is not None and not math.isnan(f) and f > 0]
    avg_flow = sum(valid_flows) / len(valid_flows) if valid_flows else 0.0

    # VAM: total_ascent / elapsed_s (in m/s, encoded with scale 1000)
    avg_vam_raw = 0
    if elapsed > 0:
        avg_vam_raw = int(total_ascent * 1000 / elapsed)

    # Respiration rate stats (decoded as breaths/min float; encode with scale 100)
    resps = [r.get('enhanced_respiration_rate', None) for r in run_records]
    valid_resps = [v for v in resps if v is not None and v > 0
                   and not (isinstance(v, float) and math.isnan(v))]
    avg_resp = int(round(sum(valid_resps) / len(valid_resps) * 100)) if valid_resps else 0xFFFF
    max_resp = int(round(max(valid_resps) * 100)) if valid_resps else 0xFFFF
    min_resp = int(round(min(valid_resps) * 100)) if valid_resps else 0xFFFF

    return {
        'start_time': start_time,
        'timestamp': end_time,
        'total_elapsed_time': elapsed_ms,
        'total_timer_time': elapsed_ms,
        'total_distance': total_dist_scaled,
        'total_ascent': int(total_ascent),
        'total_descent': int(total_descent),
        'avg_speed': avg_speed_scaled,
        'max_speed': max_speed_scaled,
        'enhanced_avg_speed': enhanced_avg_speed,
        'enhanced_max_speed': enhanced_max_speed,
        'avg_heart_rate': avg_hr,
        'max_heart_rate': max_hr,
        'start_position_lat': start_lat,
        'start_position_long': start_lon,
        'end_position_lat': end_lat,
        'end_position_long': end_lon,
        'nec_lat': nec_lat,
        'nec_long': nec_lon,
        'swc_lat': swc_lat,
        'swc_long': swc_lon,
        'sport': 2,       # cycling
        'sub_sport': 8,   # mountain
        'avg_temperature': avg_temp,
        'max_temperature': max_temp,
        'min_temperature': min_temp,
        'total_grit': total_grit,
        'avg_flow': avg_flow,
        'avg_vam': avg_vam_raw,
        'enhanced_avg_respiration_rate': avg_resp,
        'enhanced_max_respiration_rate': max_resp,
        'enhanced_min_respiration_rate': min_resp,
    }


def build_run_fit(run_records, file_id, device_infos_raw, stats,
                  session_meta=None, run_calories=0, run_metabolic_cal=0,
                  jump_messages=None):
    """Build a FIT activity file for a single run."""
    if session_meta is None:
        session_meta = {}

    # Prepare record data for the encoder
    record_dicts = []
    for r in run_records:
        rec = {
            'timestamp': r['timestamp'],
            'position_lat': r.get('position_lat', 0x7FFFFFFF),
            'position_long': r.get('position_long', 0x7FFFFFFF),
            'distance': int((r.get('distance', 0) or 0) * 100),
            'heart_rate': r.get('heart_rate', 0xFF),
            'temperature': r.get('temperature', 0x7F),
        }
        # Enhanced speed: m/s * 1000
        espeed = r.get('enhanced_speed', r.get('speed', 0)) or 0
        rec['enhanced_speed'] = int(espeed * 1000)
        # Enhanced altitude: (m + 500) * 5
        ealt = r.get('enhanced_altitude', r.get('altitude', 0)) or 0
        rec['enhanced_altitude'] = int((ealt + 500) * 5)

        # Extended per-record fields
        grit_val = r.get('grit', None)
        rec['grit'] = grit_val if grit_val is not None else float('nan')
        flow_val = r.get('flow', None)
        rec['flow'] = flow_val if flow_val is not None else float('nan')

        resp_val = r.get('enhanced_respiration_rate', None)
        if resp_val is not None and resp_val > 0:
            rec['enhanced_respiration_rate'] = int(resp_val * 100)
        else:
            rec['enhanced_respiration_rate'] = 0xFFFF

        rec['field_61'] = r.get(61, 0xFFFF)
        rec['field_66'] = r.get(66, 0xFFFF)

        record_dicts.append(rec)

    start_time = stats['start_time']
    end_time = stats['timestamp']
    jump_count = len(jump_messages) if jump_messages else 0

    file_id_fields = {
        'manufacturer': file_id.get('manufacturer', 1) if file_id else 1,
        'product': file_id.get('product', 0) if file_id else 0,
        'serial_number': file_id.get('serial_number', 0) if file_id else 0,
        'time_created': start_time,
    }

    events = [
        {'timestamp': start_time, 'event': 0, 'event_type': 0, 'data': 0},
        {'timestamp': end_time, 'event': 0, 'event_type': 4, 'data': 0},
    ]

    lap_fields = dict(stats)
    lap_fields['event'] = 9      # lap
    lap_fields['event_type'] = 1  # stop
    lap_fields['message_index'] = 0
    lap_fields['total_calories'] = run_calories
    lap_fields['jump_count'] = jump_count

    session_fields = dict(stats)
    session_fields['event'] = 9
    session_fields['event_type'] = 1
    session_fields['message_index'] = 0
    session_fields['total_calories'] = run_calories
    session_fields['first_lap_index'] = 0
    session_fields['num_laps'] = 1
    session_fields['trigger'] = 0  # activity_end
    session_fields['jump_count'] = jump_count
    session_fields['metabolic_calories'] = run_metabolic_cal

    # Copied-as-is session fields (scale for encoding)
    te = session_meta.get('total_training_effect', 0) or 0
    session_fields['total_training_effect'] = int(round(te * 10))
    tae = session_meta.get('total_anaerobic_training_effect', 0) or 0
    session_fields['total_anaerobic_training_effect'] = int(round(tae * 10))
    tlp = session_meta.get('training_load_peak', 0) or 0
    session_fields['training_load_peak'] = int(round(tlp * 65536))
    session_fields['sport_profile_name'] = (
        session_meta.get('sport_profile_name', '') or '')

    # Prepare jump messages for encoding (pre-scale values)
    encoded_jumps = None
    if jump_messages:
        encoded_jumps = []
        for jmp in jump_messages:
            ej = {
                'timestamp': jmp['timestamp'],
                'position_lat': jmp.get('position_lat', 0x7FFFFFFF),
                'position_long': jmp.get('position_long', 0x7FFFFFFF),
                'hang_time': jmp.get('hang_time', float('nan')),
                'height': jmp.get('height', float('nan')),
                'score': jmp.get('score', float('nan')),
                'distance': jmp.get('distance', float('nan')),
            }
            es = jmp.get('enhanced_speed', None)
            ej['enhanced_speed'] = int(es * 1000) if es is not None else 0xFFFFFFFF
            sp = jmp.get('speed', None)
            ej['speed'] = int(sp * 1000) if sp is not None else 0xFFFF
            encoded_jumps.append(ej)

    elapsed_s = end_time - start_time
    activity_fields = {
        'timestamp': end_time,
        'total_timer_time': int(elapsed_s * 1000),
        'num_sessions': 1,
        'type': 0,         # manual
        'event': 26,       # activity
        'event_type': 1,   # stop
        'local_timestamp': end_time,
    }

    return encode_activity_file(
        file_id_fields=file_id_fields,
        device_info_list=device_infos_raw,
        events=events,
        records=record_dicts,
        lap_fields=lap_fields,
        session_fields=session_fields,
        activity_fields=activity_fields,
        jump_messages=encoded_jumps,
    )


def derive_base_name(fit_paths):
    """Derive base output name from the first input filename."""
    first = os.path.basename(fit_paths[0])
    base, _ = os.path.splitext(first)
    # Remove common suffixes
    for suffix in ['_ACTIVITY', '_activity']:
        if base.endswith(suffix):
            base = base[:-len(suffix)]
    return base


def slice_sensor_data(sensor_json_path, runs_time_windows, base_name,
                      output_dir):
    """Slice Goodnight sensor data for each detected run.

    runs_time_windows: list of (utc_start, utc_end) Unix timestamps
    """
    with open(sensor_json_path, 'r') as f:
        sensor_data = json.load(f)

    locations = sensor_data.get('locations', {})
    suspension = sensor_data.get('suspension', {})
    sensor_start_time = sensor_data.get('start-time', 0)

    loc_times = locations.get('tUTC', [])
    susp_times = suspension.get('time', [])  # milliseconds from start

    # Convert suspension times to UTC
    susp_utc = [sensor_start_time + t / 1000.0 for t in susp_times]

    for run_idx, (utc_start, utc_end) in enumerate(runs_time_windows):
        run_num = f"{run_idx + 1:02d}"
        prefix = f"{base_name}-{run_num}"

        # Slice locations
        loc_start = bisect.bisect_left(loc_times, utc_start)
        loc_end = bisect.bisect_right(loc_times, utc_end)

        sliced_locations = {}
        for key, values in locations.items():
            if isinstance(values, list):
                sliced_locations[key] = values[loc_start:loc_end]

        # Slice suspension
        susp_start = bisect.bisect_left(susp_utc, utc_start)
        susp_end = bisect.bisect_right(susp_utc, utc_end)

        sliced_suspension = {}
        for key, values in suspension.items():
            if isinstance(values, list):
                sliced_suspension[key] = values[susp_start:susp_end]

        # Write sliced JSON
        sliced_json = dict(sensor_data)  # shallow copy for metadata
        sliced_json['locations'] = sliced_locations
        sliced_json['suspension'] = sliced_suspension
        sliced_json['_run_number'] = run_idx + 1
        sliced_json['_run_utc_start'] = utc_start
        sliced_json['_run_utc_end'] = utc_end

        json_path = os.path.join(output_dir, f"{prefix}-sensors.json")
        with open(json_path, 'w') as f:
            json.dump(sliced_json, f, indent=2)

        # Write sliced CSVs for each dyno channel
        dyno_channels = {
            'fork-dyno': 'fork',
            'shock-dyno': 'shock',
            'rearAxle-dyno': 'rearWheel',
            'frontAxle-dyno': 'frontForce',
        }

        susp_time_slice = sliced_suspension.get('time', [])
        for csv_name, susp_key in dyno_channels.items():
            values = sliced_suspension.get(susp_key, [])
            if not values or not susp_time_slice:
                continue

            csv_path = os.path.join(output_dir, f"{prefix}-{csv_name}.csv")
            with open(csv_path, 'w', newline='') as f:
                writer = csv.writer(f)
                # Convert times to seconds from run start
                t0 = susp_time_slice[0] if susp_time_slice else 0
                n = min(len(values), len(susp_time_slice))
                for i in range(n):
                    t = (susp_time_slice[i] - t0) / 1000.0
                    val = values[i]
                    writer.writerow([f"{t:.6f}", f"{val:.6f}" if isinstance(val, float) else str(val)])

        print(f"  Sensor data: {json_path}")


def main():
    parser = argparse.ArgumentParser(
        description="Extract individual downhill runs from FIT files."
    )
    parser.add_argument(
        'fit_files',
        nargs='+',
        help="One or more FIT file paths"
    )
    parser.add_argument(
        '--sensor-json',
        help="Path to Goodnight sensor JSON file"
    )
    parser.add_argument(
        '--output-dir',
        default='.',
        help="Output directory (default: current directory)"
    )
    parser.add_argument(
        '--min-run-speed',
        type=float,
        default=15.0,
        help="Minimum speed (km/h) to classify as descending (default: 15)"
    )
    parser.add_argument(
        '--min-elevation-drop',
        type=float,
        default=100.0,
        help="Minimum elevation drop (m) for a valid run (default: 100)"
    )
    parser.add_argument(
        '--min-run-duration',
        type=float,
        default=60.0,
        help="Minimum run duration in seconds (default: 60)"
    )
    parser.add_argument(
        '--gap-tolerance',
        type=float,
        default=30.0,
        help="Max gap (seconds) within a descending segment (default: 30)"
    )
    parser.add_argument(
        '--verbose', '-v',
        action='store_true',
        help="Print detailed detection info"
    )

    args = parser.parse_args()

    # Validate inputs
    for f in args.fit_files:
        if not os.path.isfile(f):
            print(f"Error: file not found: {f}", file=sys.stderr)
            sys.exit(1)

    os.makedirs(args.output_dir, exist_ok=True)

    # Read and merge FIT data
    print(f"Reading {len(args.fit_files)} FIT file(s)...")
    records, file_id, device_infos_raw, all_jumps, session_meta = \
        read_fit_records(args.fit_files)
    print(f"  Total records: {len(records)}")
    if all_jumps:
        print(f"  Total jumps: {len(all_jumps)}")

    if not records:
        print("Error: no records found in FIT files", file=sys.stderr)
        sys.exit(1)

    t0 = fit_timestamp_to_datetime(records[0]['timestamp'])
    t1 = fit_timestamp_to_datetime(records[-1]['timestamp'])
    print(f"  Time range: {t0.strftime('%Y-%m-%d %H:%M:%S')} to "
          f"{t1.strftime('%H:%M:%S')} UTC")

    # Compute total session moving time for proportional calorie allocation
    total_session_moving_time = compute_moving_time(records)

    # Detect runs
    print("\nDetecting downhill runs...")
    runs = detect_runs(
        records,
        min_run_speed=args.min_run_speed,
        min_elevation_drop=args.min_elevation_drop,
        min_run_duration=args.min_run_duration,
        gap_tolerance=args.gap_tolerance,
        verbose=args.verbose,
    )

    if not runs:
        print("No downhill runs detected. Try adjusting thresholds.")
        sys.exit(0)

    print(f"\nFound {len(runs)} run(s):")
    base_name = derive_base_name(args.fit_files)

    runs_time_windows = []

    for i, (start_idx, end_idx) in enumerate(runs):
        run_records = records[start_idx:end_idx + 1]
        run_num = f"{i + 1:02d}"

        stats = compute_summary_stats(run_records)

        # Proportional calorie allocation
        run_moving_time = compute_moving_time(run_records)
        if total_session_moving_time > 0:
            ratio = run_moving_time / total_session_moving_time
            run_calories = round(session_meta['total_calories'] * ratio)
            run_metabolic_cal = round(session_meta['metabolic_calories'] * ratio)
        else:
            run_calories = 0
            run_metabolic_cal = 0

        # Assign jumps to this run by timestamp range
        run_start_ts = run_records[0]['timestamp']
        run_end_ts = run_records[-1]['timestamp']
        run_jumps = [j for j in all_jumps
                     if run_start_ts <= j['timestamp'] <= run_end_ts]

        ts_start = fit_timestamp_to_datetime(run_start_ts)
        ts_end = fit_timestamp_to_datetime(run_end_ts)
        duration = run_end_ts - run_start_ts
        elevs = [r.get('enhanced_altitude', r.get('altitude', 0)) or 0
                 for r in run_records]
        max_speed_kmh = max(
            (r.get('enhanced_speed', r.get('speed', 0)) or 0) * 3.6
            for r in run_records
        )

        print(f"\n  Run {run_num}: {ts_start.strftime('%H:%M:%S')} - "
              f"{ts_end.strftime('%H:%M:%S')} UTC "
              f"({duration:.0f}s)")
        print(f"    Elevation: {max(elevs):.0f}m -> {min(elevs):.0f}m "
              f"(drop: {max(elevs) - min(elevs):.0f}m)")
        print(f"    Max speed: {max_speed_kmh:.1f} km/h")
        print(f"    Records: {len(run_records)}")
        if run_jumps:
            print(f"    Jumps: {len(run_jumps)}")
        if run_calories:
            print(f"    Calories: {run_calories}")

        # Build and write FIT file
        fit_data = build_run_fit(
            run_records, file_id, device_infos_raw, stats,
            session_meta=session_meta,
            run_calories=run_calories,
            run_metabolic_cal=run_metabolic_cal,
            jump_messages=run_jumps,
        )
        fit_path = os.path.join(args.output_dir, f"{base_name}-{run_num}.fit")
        with open(fit_path, 'wb') as f:
            f.write(fit_data)
        print(f"    Written: {fit_path}")

        # Track time windows for sensor slicing (UTC unix timestamps)
        utc_start = run_start_ts + FIT_EPOCH_OFFSET
        utc_end = run_end_ts + FIT_EPOCH_OFFSET
        runs_time_windows.append((utc_start, utc_end))

    # Slice sensor data if provided
    if args.sensor_json:
        print(f"\nSlicing sensor data from {args.sensor_json}...")
        slice_sensor_data(
            args.sensor_json,
            runs_time_windows,
            base_name,
            args.output_dir,
        )

    print(f"\nDone. {len(runs)} run(s) extracted.")


if __name__ == '__main__':
    main()
