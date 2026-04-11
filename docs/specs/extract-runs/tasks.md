# Extended Field Preservation - Implementation Tasks

> Auto-generated from `docs/specs/extract-runs/spec.md`. Each task maps to a spec section.
> Covers Requirements 10-12 only (Requirements 1-9 are already implemented).
> Mark tasks: `[ ]` pending, `[~]` in progress, `[x]` done, `[-]` skipped, `[!]` blocked.

---

## Phase 1: FIT Binary Encoder Extensions

- [x] **1.1** Add float32 and new field support to record definition in `fit_binary.py`
  - Extend the `record_def` list inside `encode_activity_file()` (currently at line ~665) to include 5 new fields:
    - `(114, 4, BT_FLOAT32)` — `grit` (float32, FIT field 114)
    - `(115, 4, BT_FLOAT32)` — `flow` (float32, FIT field 115)
    - `(108, 2, BT_UINT16)` — `enhanced_respiration_rate` (uint16, scale 100, FIT field 108)
    - `(61, 2, BT_UINT16)` — unknown proprietary field 61 (uint16, raw passthrough)
    - `(66, 2, BT_UINT16)` — unknown proprietary field 66 (uint16, raw passthrough)
  - In the record write loop (line ~677), pack each new field using the record dict values. Use `pack_float32()` for grit/flow (NaN = `float('nan')` as invalid sentinel), `pack_uint16()` for fields 108/61/66 (0xFFFF as invalid sentinel).
  - _Spec: Requirement 10.1-10.3_

- [x] **1.2** Add extended fields to lap definition in `fit_binary.py`
  - Extend the `lap_def` list inside `encode_activity_file()` (currently at line ~709) to include these new field definitions after the existing fields:
    - `(11, 2, BT_UINT16)` — `total_calories`
    - `(20, 2, BT_UINT16)` — `avg_temperature` (sint8 value in uint16 container per FIT convention, but store as uint16 with scale 1)
    - Actually — check FIT profile: `avg_temperature` is field 20 type sint8 in lap. Use `(20, 1, BT_SINT8)` for avg_temperature, `(23, 1, BT_SINT8)` for max_temperature, `(24, 1, BT_SINT8)` for min_temperature.
    - `(110, 4, BT_FLOAT32)` — `total_grit`
    - `(111, 4, BT_FLOAT32)` — `avg_flow`
    - `(116, 2, BT_UINT16)` — `jump_count`
    - `(112, 2, BT_UINT16)` — `avg_vam` (scale 1000)
    - `(109, 2, BT_UINT16)` — `enhanced_avg_respiration_rate` (scale 100)
    - `(110, 2, BT_UINT16)` — `enhanced_max_respiration_rate` (scale 100) — NOTE: verify field numbers against FIT SDK profile; these may differ for lap vs session
    - `(27, 4, BT_SINT32)` — `nec_lat` (lap bounding box)
    - `(28, 4, BT_SINT32)` — `nec_long`
    - `(29, 4, BT_SINT32)` — `swc_lat`
    - `(30, 4, BT_SINT32)` — `swc_long`
    - `(110, 4, BT_UINT32)` — `enhanced_avg_speed` (scale 1000)
    - `(111, 4, BT_UINT32)` — `enhanced_max_speed` (scale 1000)
  - Add matching `pack_*()` calls in the `write_data_message` call for the lap, reading values from `lap_fields` dict with appropriate invalid sentinel defaults.
  - **IMPORTANT**: Before implementing, decode the actual FIT file to verify exact field numbers for each field in the lap message context. The field numbers listed above are estimates — cross-reference with the Garmin FIT SDK profile (`Profile.xlsx` or the SDK Python source). Use `mcp__context7__resolve-library-id` and `mcp__context7__query-docs` to look up the `garmin-fit-sdk` profile.
  - _Spec: Requirements 11.1-11.9_

- [x] **1.3** Add extended fields to session definition in `fit_binary.py`
  - Extend the `session_def` list inside `encode_activity_file()` (currently at line ~756) to include all fields from task 1.2 (session has the same summary fields as lap), plus these session-only fields:
    - `enhanced_min_respiration_rate` (uint16, scale 100)
    - `metabolic_calories` (uint16, field number TBD — verify against FIT profile)
    - `total_training_effect` (uint16, scale 10 — stores 0.0-5.0 as 0-50)
    - `total_anaerobic_training_effect` (uint16, scale 10)
    - `training_load_peak` (uint32 or float32 — verify against FIT profile)
    - `sport_profile_name` (string, fixed size — verify against FIT profile, typically 16 bytes)
    - `end_position_lat` (sint32, semicircles)
    - `end_position_long` (sint32, semicircles)
  - Add matching `pack_*()` calls in the session `write_data_message`, reading from `session_fields` dict.
  - Same caveat as 1.2: verify all field numbers against the FIT SDK profile before implementing.
  - _Depends: 1.2_
  - _Spec: Requirements 11.1-11.9, 11.16-11.19_

- [x] **1.4** Add jump message encoding support to `fit_binary.py`
  - Add a new constant: `MESG_JUMP = 285` (verify against FIT SDK profile — jump messages may use a different global message number; the SDK decodes them as `jump_mesgs`).
  - Define `jump_def` field list for the jump message definition. Fields to include (verify field numbers against FIT SDK profile):
    - `(253, 4, BT_UINT32)` — timestamp
    - `(0, 4, BT_SINT32)` — position_lat (semicircles)
    - `(1, 4, BT_SINT32)` — position_long (semicircles)
    - `(2, 4, BT_FLOAT32)` — distance
    - `(3, 4, BT_UINT32)` — enhanced_speed (scale 1000)
    - `(4, 4, BT_UINT32)` — speed (scale 1000)
    - `(5, 4, BT_FLOAT32)` — hang_time
    - `(6, 4, BT_FLOAT32)` — height
    - `(7, 4, BT_FLOAT32)` — score
  - Do NOT add jump encoding to `encode_activity_file()` yet — that happens in task 2.5.
  - _Spec: Requirement 12.1, 12.3_

- [x] **1.5** Tests for FIT binary encoder extensions
  - Test that a record definition with the new fields (grit, flow, enhanced_respiration_rate, fields 61, 66) produces valid bytes with correct sizes.
  - Test that NaN float32 values are written correctly as IEEE 754 NaN bytes (`0x7FC00000` little-endian = `\x00\x00\xc0\x7f`).
  - Test that the extended lap definition includes all new fields and the total byte count matches expectations.
  - Test that the extended session definition includes all session-only fields (metabolic_calories, training effects, sport_profile_name, enhanced_min_respiration_rate, end_position).
  - Test that a jump message definition/data pair can be written and the bytes are correct.
  - Test that `encode_activity_file()` still produces valid FIT files (CRC check passes) when all new fields use their invalid sentinel values — i.e., the extension doesn't break existing functionality.
  - _Depends: 1.1, 1.2, 1.3, 1.4_
  - _Spec: Requirements 10.3, Constraint: FIT invalid sentinel values_

---

## Phase 2: Data Extraction and Statistics Computation

- [x] **2.1** Extract jump messages during FIT file reading in `extract_runs.py`
  - In `read_fit_records()` (line ~32), in addition to extracting `record_mesgs`, also extract `jump_mesgs` from each decoded file's `messages` dict.
  - Merge jump messages across all input files into a single list sorted by `timestamp`.
  - Each jump dict should contain: `timestamp`, `position_lat`, `position_long`, `distance`, `enhanced_speed`, `speed`, `hang_time`, `height`, `score`.
  - Return the jump list as a fourth element from `read_fit_records()`.
  - _Spec: Requirement 12.1_

- [x] **2.2** Extract original session-level fields during FIT file reading in `extract_runs.py`
  - In `read_fit_records()`, also extract `session_mesgs` from each decoded file's `messages` dict.
  - Aggregate across all input files: sum `total_calories` and `metabolic_calories` across sessions. For `total_training_effect`, `total_anaerobic_training_effect`, `training_load_peak`, and `sport_profile_name`, take the value from the first session.
  - Return the aggregated session metadata as a fifth element from `read_fit_records()` — a dict with keys: `total_calories`, `metabolic_calories`, `total_training_effect`, `total_anaerobic_training_effect`, `training_load_peak`, `sport_profile_name`.
  - _Spec: Requirements 11.10-11.11, 11.14, 11.16-11.19_

- [x] **2.3** Compute total session moving time in `extract_runs.py`
  - After merging all records in `main()`, compute `total_session_moving_time`: iterate all merged records, summing `(timestamps[i] - timestamps[i-1])` for each pair where `enhanced_speed > 0` (or `speed > 0` as fallback).
  - Store this value for use in proportional calorie allocation.
  - Handle edge case: if total session moving time is 0, calorie allocation defaults to 0 per run.
  - _Spec: Requirements 11.13, 11.15_

- [x] **2.4** Extend `compute_summary_stats()` with new recomputable fields
  - In `compute_summary_stats()` (line ~221), add computation of these fields and include them in the returned dict:
  - **Temperature stats**: From per-record `temperature` values, excluding `0x7F` (127, the sint8 invalid marker): compute `avg_temperature` (mean, rounded to int), `max_temperature` (max), `min_temperature` (min). If no valid values, use `0x7F` for all three.
  - **Enhanced speed stats**: From per-record `enhanced_speed` (raw float m/s): compute `enhanced_avg_speed` (mean, scaled × 1000 for encoding), `enhanced_max_speed` (max, scaled × 1000). These supplement the existing `avg_speed`/`max_speed` uint16 fields.
  - **Grit/flow**: From per-record `grit` values (excluding NaN and 0.0 if invalid): compute `total_grit` = sum. From per-record `flow` values where `flow > 0`: compute `avg_flow` = mean. If no valid values, use `0.0`.
  - **VAM**: Compute `avg_vam` = `(total_ascent / elapsed_seconds) * 3600` where `elapsed_seconds = end_time - start_time`. If elapsed is 0, use 0.
  - **Respiration**: From per-record `enhanced_respiration_rate` values (excluding invalid markers — check for NaN, 0, or 0xFFFF): compute `enhanced_avg_respiration_rate` (mean), `enhanced_max_respiration_rate` (max), `enhanced_min_respiration_rate` (min). If no valid values, use appropriate invalid sentinel.
  - **End position**: Already computed as `end_lat`/`end_lon` — rename to `end_position_lat`/`end_position_long` if not already (check: current code at line 279 uses those names already).
  - **Lap bounding box**: The session bounding box (nec_lat/long, swc_lat/long) is already computed (line 281-284). Return the same values for both lap and session — they're identical since each run has exactly one lap.
  - _Spec: Requirements 11.1-11.9_

- [x] **2.5** Compute per-run moving time and proportional calories
  - Add a helper function `compute_moving_time(run_records)` that sums inter-record time intervals where `enhanced_speed > 0` (or `speed > 0` fallback). Returns float seconds.
  - In the main loop where runs are processed, compute `run_moving_time` for each run.
  - Compute proportional calories: `run_calories = round(original_total_calories * (run_moving_time / total_session_moving_time))` and similarly for `metabolic_calories`.
  - If `total_session_moving_time == 0`, set both to `0`.
  - Add `total_calories` and `metabolic_calories` to the stats dict (or pass separately to `build_run_fit()`).
  - _Depends: 2.2, 2.3_
  - _Spec: Requirements 11.10-11.15_

- [x] **2.6** Assign jump messages to runs
  - After run detection and boundary extension in `main()`, iterate the merged jump message list. For each jump, use its `timestamp` to find which run's `[start_idx, end_idx]` time range contains it (the run's extended range, i.e., `records[start_idx]['timestamp'] <= jump['timestamp'] <= records[end_idx]['timestamp']`).
  - Build a dict mapping `run_index -> list of jump dicts` for that run.
  - Jumps not falling within any run's range are discarded.
  - _Depends: 2.1_
  - _Spec: Requirements 12.2, 12.5_

- [x] **2.7** Tests for data extraction and statistics
  - Test `compute_summary_stats()` with synthetic records containing known grit, flow, temperature, respiration values:
    - Records with all valid values: verify total_grit = sum, avg_flow = mean of non-zero, avg/max/min temperature correct.
    - Records with some invalid markers (0x7F temperature, NaN grit): verify invalids are excluded.
    - Records with all-invalid values: verify fallback to sentinel values.
  - Test `compute_moving_time()`: records with mixed zero/non-zero speeds, verify only non-zero intervals counted.
  - Test proportional calorie allocation: 100 total calories, 3 runs with moving times 10s, 20s, 30s out of 100s session → expect 10, 20, 30 calories (rounding).
  - Test edge case: `total_session_moving_time == 0` → all runs get 0 calories.
  - Test jump assignment: 5 jumps, 2 runs — verify correct assignment by timestamp range, verify out-of-range jumps discarded.
  - _Depends: 2.4, 2.5, 2.6_
  - _Spec: Requirements 11.1-11.15, 12.2, 12.5, Correctness Properties 8-11_

---

## Phase 3: Integration and Output

- [x] **3.1** Update `build_run_fit()` to pass extended record fields
  - In `build_run_fit()` (line ~311), update the record dict construction loop to include the new per-record fields:
    - `'grit'`: `r.get('grit', float('nan'))` — pass raw float, NaN if missing
    - `'flow'`: `r.get('flow', float('nan'))` — pass raw float, NaN if missing
    - `'enhanced_respiration_rate'`: `r.get('enhanced_respiration_rate', 0) or 0` — scale by 100 for uint16 encoding: `int(val * 100)` if valid, `0xFFFF` if missing/zero
    - `'field_61'`: `r.get(61, 0xFFFF)` — raw uint16 passthrough
    - `'field_66'`: `r.get(66, 0xFFFF)` — raw uint16 passthrough
  - _Depends: 1.1_
  - _Spec: Requirement 10.1-10.3_

- [x] **3.2** Update `build_run_fit()` to pass extended lap and session fields
  - In `build_run_fit()`, add the new stats fields to both `lap_fields` and `session_fields` dicts:
    - From `stats`: `avg_temperature`, `max_temperature`, `min_temperature`, `enhanced_avg_speed`, `enhanced_max_speed`, `total_grit`, `avg_flow`, `avg_vam`, `enhanced_avg_respiration_rate`, `enhanced_max_respiration_rate`, `jump_count`, lap bounding box (`nec_lat`, `nec_long`, `swc_lat`, `swc_long` — these go to both lap and session).
    - From proportional computation: `total_calories` (replace the hardcoded `0` in `session_fields`), `metabolic_calories`.
    - Session-only: `enhanced_min_respiration_rate`, `total_training_effect`, `total_anaerobic_training_effect`, `training_load_peak`, `sport_profile_name`, `end_position_lat`, `end_position_long`.
  - This requires updating `build_run_fit()` signature to accept additional parameters (original session metadata, proportional calories, jump count) or passing them through the `stats` dict.
  - _Depends: 1.2, 1.3, 2.4, 2.5_
  - _Spec: Requirements 11.1-11.19_

- [x] **3.3** Update `encode_activity_file()` to accept and write jump messages
  - Add an optional `jump_messages` parameter (default `None` or `[]`) to `encode_activity_file()`.
  - After writing all record messages and before writing the timer stop event, write the jump messages:
    1. Write the jump definition message (once, only if there are jumps).
    2. Write each jump data message with packed field values.
  - This changes the FIT message order to: File ID, Device Info, Event (start), Records, Jumps, Event (stop), Lap, Session, Activity.
  - _Depends: 1.4_
  - _Spec: Requirement 12.3_

- [x] **3.4** Wire jump messages through `build_run_fit()` and `main()`
  - Update `build_run_fit()` to accept a `jump_messages` parameter (list of jump dicts for this run).
  - Pass it through to `encode_activity_file()`.
  - In `main()`, after jump assignment (task 2.6), pass each run's jumps to `build_run_fit()`.
  - Set `jump_count` in stats to `len(run_jumps)` for each run.
  - _Depends: 2.6, 3.3_
  - _Spec: Requirements 12.3-12.4_

- [x] **3.5** Update `main()` to thread all new data through the pipeline
  - Update the `read_fit_records()` call to unpack the new return values (jumps, original session metadata).
  - Compute `total_session_moving_time` after reading records.
  - In the per-run loop:
    1. Compute `run_moving_time` and proportional calories.
    2. Look up run's assigned jumps.
    3. Merge everything into the `stats` dict or `build_run_fit()` arguments.
  - _Depends: 2.1, 2.2, 2.3, 2.5, 2.6, 3.1, 3.2, 3.4_
  - _Spec: Requirements 10-12 (integration)_

- [x] **3.6** Update verbose output to include jump count per run
  - In the per-run print block in `main()` (line ~584), add a line: `print(f"    Jumps: {jump_count}")` when verbose is enabled (or always, since the current code prints detailed info unconditionally for each run).
  - _Depends: 3.5_
  - _Spec: Requirement 12.6_

- [x] **3.7** Integration tests: end-to-end with real FIT data
  - Run `extract_runs.py` against `data/trestle-hard-mapping/Garmin/16875289215_ACTIVITY.fit` with the extended code.
  - Decode each output FIT file with `garmin-fit-sdk` Decoder (`enable_crc_check=True`) — verify no CRC errors (Property 2).
  - Verify output records contain `grit`, `flow`, `enhanced_respiration_rate` fields with non-NaN values where the source had them.
  - Verify session/lap `total_grit` equals sum of per-record `grit` (Property 8).
  - Verify session/lap `avg_flow` equals mean of non-zero per-record `flow` (Property 8).
  - Verify session/lap `jump_count` equals the number of `jump_mesgs` in the decoded output (Property 9).
  - Verify sum of per-run `total_calories` <= original session's 118 (Property 10).
  - Verify `min_temperature <= avg_temperature <= max_temperature` (Property 11).
  - Verify `enhanced_avg_speed` and `enhanced_max_speed` are present and reasonable (non-zero for downhill runs).
  - Verify `total_training_effect`, `total_anaerobic_training_effect`, `training_load_peak` match original session values (0.6, 0.0, 6.688).
  - _Depends: 3.5_
  - _Spec: Correctness Properties 2, 8, 9, 10, 11_

- [x] **3.8** Integration test: multi-file input with calorie aggregation
  - Run against `data/trestle-hard-mapping/Garmin/*.fit` (3 files).
  - Verify that `total_calories` and `metabolic_calories` are summed across all original sessions before proportional allocation.
  - Verify per-run calories are proportional to moving time ratio, within ±1 rounding tolerance.
  - _Depends: 3.5_
  - _Spec: Requirement 11.14, Correctness Property 10_

---

## Phase 4: Documentation

- [x] **4.1** Update README with extended field preservation details
  - In `README.md`, under the `extract_runs.py` section, add a new subsection (e.g., `#### Data fields in output FIT files`) that documents what data is carried into each per-run FIT file and how.
  - Organize the documentation by allocation strategy, mirroring the spec's Per-Field Allocation Strategy table:
    - **Passthrough (per-record)**: grit, flow, enhanced_respiration_rate, and proprietary fields 61/66 are copied as-is from each source record into the output record. Invalid sentinel values used when a field is missing from a source record.
    - **Recomputed from records**: temperature stats (avg/max/min), enhanced speed stats, total_grit (sum), avg_flow (mean of non-zero), avg_vam, respiration rate stats, end position, lap bounding box, and jump_count are all computed from the per-record data within each run — these are exact, not estimated.
    - **Proportional by moving time**: total_calories and metabolic_calories are allocated proportionally based on each run's moving time (time spent with speed > 0) relative to the total session moving time. Sum of per-run values may be less than the original session total because some calories are burned during lift rides and transitions outside detected runs.
    - **Copied as-is from original session**: total_training_effect, total_anaerobic_training_effect, training_load_peak, and sport_profile_name are copied unchanged from the original session. Training effect scores are nonlinear physiological metrics that cannot be meaningfully split across runs.
  - Also mention jump event preservation: Garmin-detected jump events (with position, hang time, height, speed, and score) are sliced by timestamp and included in each run's output FIT file.
  - Keep the documentation concise — a short paragraph per strategy category plus the table, not exceeding ~40 lines total.
  - _Depends: 3.5_
  - _Spec: Requirements 10-12_
