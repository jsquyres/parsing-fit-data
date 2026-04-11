# c360-fit-files

Python tools for processing Garmin FIT files from downhill mountain bike sessions. Built for lift-served bike park data (e.g., Trestle Bike Park at Winter Park, Virginia Canyon near Idaho Springs) where a single recording session contains multiple downhill runs interspersed with chairlift/gondola rides back to the top.

## Scripts

### `shift_time.py` — Time-shift a FIT file

Reads a FIT file, computes the delta between the original start time and a new start time you specify, then shifts every timestamp in the file by that delta. The output is a valid FIT file with correct CRC that can be imported into Garmin Connect, Strava, etc.

All timestamps are shifted uniformly: record data, session/lap summaries, events, device info, file creation time — everything.

```
python shift_time.py input.fit --new-start "2026-03-20T14:15:00-04:00"
python shift_time.py input.fit --new-start "2026-03-20T14:15:00-04:00" --output output.fit
```

| Argument | Description |
|----------|-------------|
| `input.fit` | Input FIT file (positional) |
| `--new-start` | New start time in ISO 8601 format with timezone (required) |
| `--output` | Output FIT file path. Default: `<input>_shifted.fit` |

### `extract_runs.py` — Extract downhill runs from a session

Reads one or more FIT files from a single bike park session, detects individual downhill runs using speed and elevation heuristics, and writes each run as a standalone FIT activity file. Optionally slices Goodnight suspension telemetry data for each run.

```
# Basic usage
python extract_runs.py data/trestle-hard-mapping/Garmin/*.fit --output-dir ./runs/

# With sensor data
python extract_runs.py data/trestle-hard-mapping/Garmin/*.fit \
  --sensor-json data/trestle-hard-mapping/Sensors/Goodnight-08-12-01.json \
  --output-dir ./runs/

# With tuned thresholds
python extract_runs.py data/virginia-canyon/Garmin/*.fit \
  --min-elevation-drop 80 \
  --min-run-speed 12 \
  --verbose
```

| Argument | Description |
|----------|-------------|
| `fit_files` | One or more FIT file paths (positional, supports shell glob) |
| `--sensor-json` | Path to Goodnight sensor JSON file (optional) |
| `--output-dir` | Output directory, created if needed (default: `.`) |
| `--min-run-speed` | Minimum speed in km/h to classify as descending (default: 15) |
| `--min-elevation-drop` | Minimum elevation drop in meters for a valid run (default: 100) |
| `--min-run-duration` | Minimum run duration in seconds (default: 60) |
| `--gap-tolerance` | Max gap in seconds allowed within a descending segment (default: 30) |
| `--verbose`, `-v` | Print detailed detection info including skipped segments |

#### Output files

For each detected run, numbered sequentially:

| File | Description |
|------|-------------|
| `<base>-01.fit` | Standalone FIT activity file with session/lap metadata, importable to Garmin Connect or Strava |
| `<base>-01-sensors.json` | Sliced Goodnight JSON with locations and suspension data for this run's time window |
| `<base>-01-fork-dyno.csv` | Fork suspension travel vs. time |
| `<base>-01-shock-dyno.csv` | Rear shock travel vs. time |
| `<base>-01-rearAxle-dyno.csv` | Rear axle data vs. time |
| `<base>-01-frontAxle-dyno.csv` | Front axle force vs. time |

The base name is derived from the first input FIT filename. Sensor files are only written when `--sensor-json` is provided and data exists for the run's time window.

#### Data fields in output FIT files

Each per-run FIT file includes comprehensive data from the original session, preserved using the strategy best suited to each field type:

**Passthrough (per-record):** `grit`, `flow`, `enhanced_respiration_rate`, and proprietary fields 61/66 are copied as-is from each source record. FIT invalid sentinel values are used when a field is absent from a source record.

**Recomputed from records:** These summary fields are computed exactly from the per-record data within each run:
- Temperature: `avg_temperature`, `max_temperature`, `min_temperature`
- Speed: `enhanced_avg_speed`, `enhanced_max_speed`
- Trail metrics: `total_grit` (sum), `avg_flow` (mean of non-zero), `avg_vam`
- Respiration: `enhanced_avg_respiration_rate`, `enhanced_max_respiration_rate`, `enhanced_min_respiration_rate`
- Position: `end_position_lat/long`, lap bounding box

**Proportional by moving time:** `total_calories` and `metabolic_calories` are allocated proportionally based on each run's moving time (speed > 0) relative to the total session. The sum of per-run values may be less than the original session total, with the difference representing calories burned during lifts and transitions.

**Copied as-is from original session:** `total_training_effect`, `total_anaerobic_training_effect`, `training_load_peak`, and `sport_profile_name` are copied unchanged. Training effect scores are nonlinear physiological metrics that cannot be meaningfully split across runs.

**Jump events:** Garmin-detected jumps (with position, hang time, height, speed, and score) are sliced by timestamp into each run's output FIT file. The `jump_count` field in lap/session messages reflects the actual number of jumps in that run.

#### How run detection works

The algorithm classifies each GPS trackpoint by speed and elevation trend, then groups contiguous "fast descending" segments:

1. Speed and elevation are smoothed with a rolling average (7-sample window)
2. A point is classified as "descending" if speed exceeds `--min-run-speed` and elevation is dropping over a 20-sample window
3. Contiguous descending segments are merged when gaps are shorter than `--gap-tolerance`
4. Segments are filtered by minimum elevation drop and minimum duration
5. Each run is extended slightly to include the pause at the top and slowdown at the bottom

If too few or too many runs are detected, adjust the thresholds. Common adjustments:
- **Too few runs**: Lower `--min-elevation-drop` or `--min-run-speed`
- **Too many fragments**: Increase `--gap-tolerance` or `--min-run-duration`
- **Runs split at mid-mountain**: Increase `--gap-tolerance` (a pause mid-run may cause a split)

## Module: `fit_binary.py`

Low-level FIT binary protocol parser and encoder used by both scripts. Handles:

- **CRC-16** calculation (polynomial 0xCC01)
- **Binary parser** that preserves raw bytes for every record, including unknown/proprietary Garmin fields. Handles both normal and compressed timestamp headers.
- **Binary encoder** for writing valid FIT activity files with file ID, device info, events, records, lap, session, and activity messages
- **Timestamp utilities** for converting between FIT epoch (Dec 31, 1989) and Python datetimes

This module works at the protocol level rather than relying on third-party encoders, because:
- The official Garmin FIT Python SDK (`garmin-fit-sdk`) only supports decoding, not encoding
- Third-party encoders (`fit_tool`) crash on newer Garmin field IDs

## Data

The `data/` directory contains sample datasets:

### `data/trestle-hard-mapping/`

A lift-served session at Trestle Bike Park, Winter Park, CO (2024-08-12). Three auto-split FIT files covering ~4.5 hours with 12 detected downhill runs. Elevation range: 2780m–3310m.

### `data/virginia-canyon/`

A session at Virginia Canyon near Idaho Springs, CO (2024-10-14). Single FIT file covering ~3 hours with 2 detected downhill runs. Elevation range: 2275m–2640m.

Both datasets include Goodnight suspension telemetry (fork/shock/axle sensors at ~201 Hz with GPS at ~1 Hz).

## Setup

```
pip install -r requirements.txt
```

Requires Python 3.8+. The only external dependency is `garmin-fit-sdk` for reading FIT files. All writing is handled by `fit_binary.py` using only the standard library.
