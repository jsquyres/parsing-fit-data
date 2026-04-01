# Downhill Run Extraction Requirements

> **Status**: draft
> **Depends on**: none
> **Domain**: infrastructure
> **Keywords**: garmin, fit, downhill, mountain-bike, run-detection, elevation, speed, goodnight, suspension, telemetry
> **Provides**: run-detection, fit-activity-encoding, sensor-data-slicing, multi-file-merge, summary-statistics
> **Implemented**: extract_runs.py, fit_binary.py
>
> Detect and extract individual downhill runs from lift-served mountain bike sessions, producing standalone FIT activity files and sliced Goodnight suspension telemetry.

## Introduction

Lift-served mountain bike parks (e.g., Trestle Bike Park at Winter Park, CO) involve repeated cycles: ride a chairlift or gondola to the top, descend a trail, and repeat. A Garmin bike computer records the entire session -- including lift rides, pauses, and transitions -- as one or more continuous FIT files. For analysis, training platforms, and suspension telemetry correlation, each downhill run needs to be isolated as a standalone activity.

This script reads one or more FIT files from a single session (Garmin may auto-split long recordings), merges them into a unified timeline, and detects individual downhill runs using speed and elevation heuristics. The Garmin records continuously during lift rides (no auto-pause), so the detection algorithm must distinguish fast downhill riding from slow lift transport and stationary pauses.

Each detected run is written as a standalone FIT activity file with proper session, lap, and activity metadata so it can be imported into Garmin Connect, Strava, or similar platforms as an independent ride. The FIT encoding uses the `fit_binary` module since the official Garmin FIT Python SDK has no encoder.

Optionally, the script correlates Goodnight suspension telemetry data (fork/shock/axle sensors at ~201 Hz with GPS at ~1 Hz) with each detected run, slicing both the JSON telemetry and per-channel CSV dyno files to matching time windows.

## Glossary

- **FIT_File**: A binary file following the Garmin FIT protocol containing sport/fitness data.
- **FIT_Epoch**: The FIT time reference: December 31, 1989, 00:00:00 UTC. FIT timestamps are uint32 seconds since this epoch.
- **Record_Message**: A FIT data message (global message #20) containing a single GPS trackpoint with timestamp, position, speed, elevation, heart rate, and other per-second data.
- **Session_Message**: A FIT summary message (global #18) with aggregate statistics for an entire activity: elapsed time, distance, speed, heart rate, bounding box.
- **Lap_Message**: A FIT summary message (global #19) with aggregate statistics for a lap within an activity.
- **Activity_Message**: A FIT wrapper message (global #34) with top-level activity metadata: total timer time, session count, type.
- **Downhill_Run**: A contiguous segment of Record_Messages characterized by high speed and decreasing elevation, representing a single descent from near-summit to near-base.
- **Lift_Phase**: A segment where the rider is on a chairlift or gondola, characterized by near-zero speed and increasing elevation.
- **Goodnight_Sensor**: A suspension telemetry system that records fork travel, shock travel, and axle forces at ~201 Hz, with GPS locations at ~1 Hz, storing data in JSON format.
- **Dyno_Channel**: A single suspension sensor data stream (fork, shock, rear axle, or front axle) stored as a time-value CSV.
- **Gap_Tolerance**: The maximum duration in seconds that a non-descending interval may last within a run before the run is split into two separate segments.
- **Elevation_Drop**: The difference between the maximum and minimum elevation within a candidate run segment, in meters.

## Requirements

### Requirement 1: CLI Interface

**User Story:** As a user, I want to specify input FIT files and tuning parameters on the command line, so that I can extract runs with a single command.

#### Acceptance Criteria

1. THE script SHALL accept one or more positional FIT file path arguments (supporting shell glob expansion).
2. THE script SHALL accept an optional `--sensor-json` argument for the Goodnight sensor JSON file path.
3. THE script SHALL accept an optional `--output-dir` argument (default: current directory), creating it if it does not exist.
4. THE script SHALL accept optional numeric thresholds: `--min-run-speed` (default 15.0 km/h), `--min-elevation-drop` (default 100.0 m), `--min-run-duration` (default 60.0 s), `--gap-tolerance` (default 30.0 s).
5. THE script SHALL accept an optional `--verbose` / `-v` flag for detailed detection output.
6. WHEN any input FIT file does not exist, THE script SHALL print an error to stderr and exit with code 1.

### Requirement 2: Multi-File Merge

**User Story:** As a user, I want to provide multiple FIT files from the same session and have them treated as one timeline, so that Garmin auto-split files are handled transparently.

#### Acceptance Criteria

1. THE script SHALL sort input file paths lexicographically before processing.
2. THE script SHALL decode each file using `garmin-fit-sdk` Decoder with `apply_scale_and_offset=True` and `convert_datetimes_to_dates=False`.
3. THE script SHALL merge all Record_Messages across files into a single list sorted by timestamp.
4. THE script SHALL capture File ID metadata (manufacturer, product, serial_number) from the first file.
5. THE script SHALL extract raw Device Info definition and data bytes from the first file only, using `fit_binary.parse_fit_file`.
6. WHEN no Record_Messages are found across all files, THE script SHALL print an error to stderr and exit with code 1.

### Requirement 3: Downhill Run Detection

**User Story:** As a user, I want the script to automatically identify each downhill run in my session, so that I don't have to manually specify time ranges.

#### Acceptance Criteria

1. THE script SHALL extract timestamp, speed (m/s), and elevation (m) from each Record_Message, preferring `enhanced_speed` over `speed` and `enhanced_altitude` over `altitude`.
2. THE script SHALL convert speed to km/h and apply a centered rolling average with a 7-sample window to both speed and elevation arrays.
3. THE script SHALL classify a point as "descending" when smoothed speed >= `min_run_speed` AND elevation is dropping over a 20-sample window (lookback 10, lookahead 10).
4. THE script SHALL group contiguous "descending" points into segments, allowing non-descending gaps up to `gap_tolerance` seconds.
5. THE script SHALL reject segments where Elevation_Drop < `min_elevation_drop` or duration < `min_run_duration`.
6. THE script SHALL extend each run's start backwards up to 60 seconds to include a pause at the top (speed < 3 km/h, no time gap > 10 seconds).
7. THE script SHALL extend each run's end forwards up to 30 seconds to include the slowdown at the bottom (speed > 0 but < `min_run_speed`, no time gap > 10 seconds).
8. WHEN `--verbose` is set, THE script SHALL print details for each skipped segment (reason, elevation drop) and each detected run (time range, duration, elevation drop, max speed).

### Requirement 4: FIT Activity File Output

**User Story:** As a user, I want each extracted run written as a standalone FIT file that Garmin Connect and Strava accept as a valid activity.

#### Acceptance Criteria

1. THE script SHALL write each run as a FIT activity file using `fit_binary.encode_activity_file`.
2. THE output FIT file SHALL contain messages in this order: File ID, Device Info, Event (timer start), Record Messages, Event (timer stop), Lap, Session, Activity.
3. THE File ID message SHALL have type=activity, manufacturer/product/serial_number copied from the original, and time_created set to the run's start timestamp.
4. THE Device Info messages SHALL be raw byte copies from the original first FIT file.
5. THE Record Messages SHALL contain: timestamp, position_lat (semicircles), position_long (semicircles), distance (m * 100), enhanced_speed (m/s * 1000), enhanced_altitude ((m + 500) * 5), heart_rate, temperature.
6. THE Lap and Session messages SHALL contain computed summary statistics: start_time, timestamp (end), total_elapsed_time (s * 1000), total_timer_time (s * 1000), total_distance (m * 100), total_ascent, total_descent, avg/max speed (m/s * 1000, clamped to uint16 max 65535), avg/max heart_rate, sport=cycling, sub_sport=mountain.
7. THE Session message SHALL additionally contain bounding box (nec_lat, nec_long, swc_lat, swc_long), total_calories=0, first_lap_index=0, num_laps=1, trigger=activity_end.
8. THE Activity message SHALL contain: timestamp (run end), total_timer_time (s * 1000), num_sessions=1, type=manual, event=activity, event_type=stop, local_timestamp (run end).
9. THE output FIT file SHALL pass CRC validation by the `garmin-fit-sdk` Decoder with `enable_crc_check=True`.

### Requirement 5: Summary Statistics Computation

**User Story:** As a user, I want accurate lap and session summaries, so that the extracted runs display correct metrics in Garmin Connect and Strava.

#### Acceptance Criteria

1. THE script SHALL compute total distance as `distance[-1] - distance[0]` when the distance field is monotonically increasing; otherwise, it SHALL estimate from `sum(speed * dt)`.
2. THE script SHALL compute total ascent and total descent as the sum of positive and negative point-to-point elevation differences, respectively.
3. THE script SHALL compute average speed as the mean of non-zero speed values.
4. THE script SHALL compute max speed as the maximum speed value.
5. THE script SHALL compute average and max heart rate from valid values only (excluding 0xFF invalid markers).
6. THE script SHALL compute the bounding box (nec_lat, nec_long, swc_lat, swc_long) from the min/max of valid position values (excluding 0x7FFFFFFF invalid markers).
7. THE script SHALL compute start and end positions from the first and last valid lat/lon values.

### Requirement 6: Output Naming

**User Story:** As a user, I want predictable, sequentially numbered output filenames, so that I can easily identify runs.

#### Acceptance Criteria

1. THE script SHALL derive the base name from the first input filename by stripping `_ACTIVITY` suffix and `.fit` extension.
2. THE script SHALL number runs sequentially with a 2-digit zero-padded suffix: `<base>-01.fit`, `<base>-02.fit`, etc.
3. THE script SHALL write output files to the directory specified by `--output-dir`.

### Requirement 7: Goodnight Sensor Data Slicing

**User Story:** As a user, I want the suspension telemetry data sliced to match each detected run, so that I can analyze suspension performance per run.

#### Acceptance Criteria

1. WHEN `--sensor-json` is provided, THE script SHALL load the Goodnight JSON file.
2. THE script SHALL convert each run's FIT start/end timestamps to UTC Unix timestamps (FIT_Timestamp + 631065600).
3. THE script SHALL slice the `locations` arrays (latitude, longitude, altitude, speed, tUTC) using binary search on the `tUTC` array.
4. THE script SHALL convert the `suspension.time` array (ms offsets from `start-time`) to UTC timestamps and slice all suspension arrays (time, fork, shock, rearWheel, frontForce, rearForce) using binary search.
5. THE script SHALL write a per-run JSON file containing: shallow copy of original metadata, sliced locations, sliced suspension, and added fields `_run_number`, `_run_utc_start`, `_run_utc_end`.
6. THE script SHALL write per-run CSV files for each dyno channel (fork-dyno, shock-dyno, rearAxle-dyno, frontAxle-dyno) as 2-column CSVs with no header: time in seconds from run start (6 decimal places), sensor value (6 decimal places).
7. THE script SHALL truncate CSV iteration to the shorter of the values and time arrays to prevent bogus data.
8. THE script SHALL skip CSV writing for a channel when either the values or time array is empty for the run's time window.

### Requirement 8: Sensor Output Naming

**User Story:** As a user, I want sensor output files named consistently alongside the FIT files, so that I can match them.

#### Acceptance Criteria

1. THE sensor JSON SHALL be named `<base>-<NN>-sensors.json`.
2. THE dyno CSVs SHALL be named `<base>-<NN>-fork-dyno.csv`, `<base>-<NN>-shock-dyno.csv`, `<base>-<NN>-rearAxle-dyno.csv`, `<base>-<NN>-frontAxle-dyno.csv`.
3. THE numbering SHALL match the FIT file numbering (same `<NN>` for the same run).

### Requirement 9: User Feedback

**User Story:** As a user, I want to see what was detected and written, so that I can verify the results.

#### Acceptance Criteria

1. THE script SHALL print the number of input files and total records.
2. THE script SHALL print the time range of the merged data.
3. THE script SHALL print the total number of detected runs.
4. THE script SHALL print per-run details: time range, duration, elevation range, elevation drop, max speed, record count, output path.
5. WHEN `--sensor-json` is provided, THE script SHALL print the sensor output paths.

## Diagrams

### Component Diagram

```mermaid
graph TD
    CLI["extract_runs.py<br/>CLI + Orchestration"]
    SDK["garmin-fit-sdk<br/>FIT Decoder"]
    FB["fit_binary.py<br/>Binary Parser + Encoder"]
    DET["detect_runs()<br/>Run Detection"]
    STATS["compute_summary_stats()<br/>Statistics"]
    SENSOR["slice_sensor_data()<br/>Sensor Slicing"]

    CLI -->|"decode records"| SDK
    CLI -->|"extract device info"| FB
    CLI -->|"detect runs"| DET
    CLI -->|"compute stats"| STATS
    CLI -->|"encode FIT"| FB
    CLI -->|"slice sensors"| SENSOR

    INPUT["Input FIT File(s)"] --> CLI
    SJSON["Goodnight JSON"] -.->|"optional"| CLI
    CLI --> FITOUT["Per-run FIT Files"]
    CLI -.-> JSONOUT["Per-run Sensor JSON"]
    CLI -.-> CSVOUT["Per-run Dyno CSVs"]
```

### Data Flow

```mermaid
flowchart LR
    A["Read FIT files<br/>via garmin-fit-sdk"] --> B["Merge records<br/>by timestamp"]
    B --> C["Smooth speed<br/>and elevation"]
    C --> D["Classify points<br/>descending/other"]
    D --> E["Group segments<br/>with gap tolerance"]
    E --> F["Filter by<br/>elev drop + duration"]
    F --> G["Extend<br/>boundaries"]
    G --> H["Compute stats<br/>per run"]
    H --> I["Encode FIT<br/>per run"]
    G --> J["Slice sensor<br/>data per run"]
```

### State Machine

```mermaid
stateDiagram-v2
    [*] --> NotDescending
    NotDescending --> Descending: speed >= threshold<br/>AND elev dropping
    Descending --> GapInRun: speed < threshold
    GapInRun --> Descending: speed >= threshold<br/>within gap tolerance
    GapInRun --> NotDescending: gap > tolerance
    Descending --> RunComplete: segment ends
    RunComplete --> FilterCheck
    FilterCheck --> ValidRun: elev drop >= min<br/>AND duration >= min
    FilterCheck --> Rejected: below thresholds
    ValidRun --> [*]
    Rejected --> [*]
```

## Constraints

- Must use `garmin-fit-sdk` (PyPI) for decoding FIT files and `fit_binary` (local) for encoding. Must not use other FIT libraries.
- Must decode with `convert_datetimes_to_dates=False` to keep raw FIT timestamps as integers for consistent arithmetic.
- Must parse the first file with `fit_binary.parse_fit_file` only once (not every file) to extract raw device info bytes.
- Output FIT files must be valid standalone activities importable to Garmin Connect and Strava.
- Speed values in uint16 lap/session fields must be clamped to 65535 to prevent overflow.
- Sensor slicing must use binary search (not linear scan) on sorted timestamp arrays for efficiency.
- CSV iteration must truncate to the shorter of values and time arrays.
- No external dependencies beyond `garmin-fit-sdk` and Python standard library.

## Correctness Properties

### Property 1: Run Temporal Ordering

*For any* list of detected runs, run N's end timestamp shall be less than run N+1's start timestamp (runs do not overlap).
**Validates: Requirements 3.4-3.5**

### Property 2: CRC Validity

*For any* output FIT file, the `garmin-fit-sdk` Decoder with `enable_crc_check=True` shall decode it without CRC errors.
**Validates: Requirements 4.1, 4.9**

### Property 3: Record Coverage

*For any* detected run with index range [start, end], the output FIT file shall contain exactly `end - start + 1` Record_Messages with timestamps matching the source records.
**Validates: Requirements 4.2, 4.5**

### Property 4: Summary Consistency

*For any* output FIT file, the session's `total_elapsed_time` shall equal `(last_record_timestamp - first_record_timestamp) * 1000` and the session's `start_time` shall equal the first record's timestamp.
**Validates: Requirements 4.6-4.8, 5.1-5.7**

### Property 5: Sensor Time Alignment

*For any* run with a sensor JSON provided, the sliced `locations.tUTC` array's first value shall be >= the run's UTC start time and its last value shall be <= the run's UTC end time.
**Validates: Requirements 7.2-7.4**

### Property 6: Elevation Drop Threshold

*For any* detected run, the difference between the maximum and minimum elevation within the run's record range shall be >= `min_elevation_drop`.
**Validates: Requirements 3.5**

### Property 7: Duration Threshold

*For any* detected run, the duration (last timestamp - first timestamp of the core descending segment) shall be >= `min_run_duration`.
**Validates: Requirements 3.5**

## Out of Scope

- Real-time or streaming run detection (only operates on completed recordings)
- Trail identification or matching (runs may be on different trails)
- Modifying timestamps in output files (timestamps are preserved from original)
- Re-encoding proprietary Garmin fields beyond device info (e.g., jump detection, grit/flow)
- Correlating runs across different sessions or days
- Uploading output files to Garmin Connect or Strava (user does this manually)
- Power meter, cadence, or other sensor data beyond what is in the FIT record messages
- Goodnight sensor calibration or unit conversion
- GUI or interactive mode
- Automatic threshold tuning based on ride characteristics
