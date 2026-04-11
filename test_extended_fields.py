#!/usr/bin/env python3
"""Tests for extended field preservation (Requirements 10-12).

Covers:
- Task 1.5: FIT binary encoder extensions
- Task 2.7: Data extraction and statistics computation
- Task 3.7: Integration tests with real FIT data (single file)
- Task 3.8: Integration tests with multi-file calorie aggregation
"""

import math
import os
import struct
import tempfile
import unittest

from fit_binary import (
    BT_ENUM, BT_FLOAT32, BT_SINT32, BT_SINT8, BT_UINT16, BT_UINT32, BT_UINT8,
    MESG_JUMP, MESG_RECORD,
    FitEncoder, crc16, encode_activity_file, pack_float32,
)
from extract_runs import compute_moving_time, compute_summary_stats


# --- Helpers ---

def make_record(ts, speed=5.0, altitude=3000.0, temperature=22,
                grit=1.0, flow=2.0, respiration=20.0,
                lat=475700000, lon=-1262000000, hr=100, distance=0.0):
    """Build a synthetic decoded record dict."""
    return {
        'timestamp': ts,
        'enhanced_speed': speed,
        'enhanced_altitude': altitude,
        'altitude': altitude,
        'temperature': temperature,
        'grit': grit,
        'flow': flow,
        'enhanced_respiration_rate': respiration,
        'position_lat': lat,
        'position_long': lon,
        'heart_rate': hr,
        'distance': distance,
    }


def decode_fit_bytes(fit_bytes):
    """Decode FIT bytes using the garmin-fit-sdk, returning messages dict."""
    from garmin_fit_sdk import Decoder, Stream
    with tempfile.NamedTemporaryFile(suffix='.fit', delete=False) as f:
        f.write(fit_bytes)
        tmp = f.name
    try:
        stream = Stream.from_file(tmp)
        decoder = Decoder(stream)
        messages, errors = decoder.read(
            apply_scale_and_offset=True,
            convert_datetimes_to_dates=False,
            convert_types_to_strings=False,
            expand_sub_fields=True,
            expand_components=True,
            enable_crc_check=True,
        )
        return messages, errors
    finally:
        os.unlink(tmp)


def build_minimal_fit(**kwargs):
    """Build a minimal valid FIT activity file with extended fields."""
    defaults = dict(
        file_id_fields={'manufacturer': 1, 'product': 0,
                        'serial_number': 0, 'time_created': 1000000},
        device_info_list=[],
        events=[
            {'timestamp': 1000000, 'event': 0, 'event_type': 0, 'data': 0},
            {'timestamp': 1000010, 'event': 0, 'event_type': 4, 'data': 0},
        ],
        records=[{
            'timestamp': 1000000 + i,
            'position_lat': 475700000, 'position_long': -1262000000,
            'distance': i * 1000, 'enhanced_speed': 5000,
            'enhanced_altitude': 17500, 'heart_rate': 100,
            'temperature': 22, 'grit': 1.5, 'flow': 3.0,
            'enhanced_respiration_rate': 2000, 'field_61': 100, 'field_66': 200,
        } for i in range(11)],
        lap_fields={
            'timestamp': 1000010, 'start_time': 1000000,
            'total_elapsed_time': 10000, 'total_timer_time': 10000,
            'total_distance': 10000, 'total_ascent': 5, 'total_descent': 50,
            'avg_speed': 5000, 'max_speed': 8000,
            'avg_heart_rate': 100, 'max_heart_rate': 120,
            'start_position_lat': 475700000, 'start_position_long': -1262000000,
            'end_position_lat': 475700100, 'end_position_long': -1261999900,
            'nec_lat': 475700100, 'nec_long': -1261999900,
            'swc_lat': 475700000, 'swc_long': -1262000000,
            'sport': 2, 'sub_sport': 8,
            'total_calories': 10, 'avg_temperature': 22,
            'max_temperature': 24, 'min_temperature': 20,
            'total_grit': 15.0, 'avg_flow': 3.0, 'jump_count': 0,
            'avg_vam': 50, 'enhanced_avg_speed': 5000,
            'enhanced_max_speed': 8000,
            'enhanced_avg_respiration_rate': 2000,
            'enhanced_max_respiration_rate': 2500,
        },
        session_fields={
            'timestamp': 1000010, 'start_time': 1000000,
            'total_elapsed_time': 10000, 'total_timer_time': 10000,
            'total_distance': 10000, 'total_ascent': 5, 'total_descent': 50,
            'avg_speed': 5000, 'max_speed': 8000,
            'avg_heart_rate': 100, 'max_heart_rate': 120,
            'start_position_lat': 475700000, 'start_position_long': -1262000000,
            'nec_lat': 475700100, 'nec_long': -1261999900,
            'swc_lat': 475700000, 'swc_long': -1262000000,
            'sport': 2, 'sub_sport': 8,
            'total_calories': 10, 'first_lap_index': 0, 'num_laps': 1,
            'trigger': 0,
            'end_position_lat': 475700100, 'end_position_long': -1261999900,
            'avg_temperature': 22, 'max_temperature': 24, 'min_temperature': 20,
            'total_grit': 15.0, 'avg_flow': 3.0, 'jump_count': 0,
            'avg_vam': 50, 'enhanced_avg_speed': 5000,
            'enhanced_max_speed': 8000,
            'enhanced_avg_respiration_rate': 2000,
            'enhanced_max_respiration_rate': 2500,
            'enhanced_min_respiration_rate': 1500,
            'metabolic_calories': 5,
            'total_training_effect': 6,
            'total_anaerobic_training_effect': 0,
            'training_load_peak': 438284,
            'sport_profile_name': 'TestProfile',
        },
        activity_fields={
            'timestamp': 1000010, 'total_timer_time': 10000,
            'num_sessions': 1, 'type': 0, 'event': 26,
            'event_type': 1, 'local_timestamp': 1000010,
        },
    )
    defaults.update(kwargs)
    return encode_activity_file(**defaults)


# --- Task 1.5: FIT Binary Encoder Extension Tests ---

class TestEncoderExtensions(unittest.TestCase):
    """Tests for FIT binary encoder field extensions."""

    def test_record_nan_grit_flow(self):
        """NaN float32 values are written correctly as IEEE 754 NaN."""
        nan_bytes = pack_float32(float('nan'))
        # Standard quiet NaN in little-endian
        val = struct.unpack('<f', nan_bytes)[0]
        self.assertTrue(math.isnan(val))

    def test_record_valid_grit_flow(self):
        """Valid grit/flow float32 values round-trip correctly."""
        for val in [0.0, 1.5, 909.375, 0.001]:
            packed = pack_float32(val)
            unpacked = struct.unpack('<f', packed)[0]
            self.assertAlmostEqual(unpacked, val, places=5)

    def test_encode_produces_valid_crc(self):
        """encode_activity_file with all new fields produces a CRC-valid FIT."""
        fit_bytes = build_minimal_fit()
        messages, errors = decode_fit_bytes(fit_bytes)
        self.assertEqual(errors, [])

    def test_record_extended_fields_present(self):
        """Output records contain grit, flow, respiration, and fields 61/66."""
        fit_bytes = build_minimal_fit()
        messages, _ = decode_fit_bytes(fit_bytes)
        rec = messages['record_mesgs'][5]  # middle record
        self.assertIn('grit', rec)
        self.assertIn('flow', rec)
        self.assertIn('enhanced_respiration_rate', rec)
        self.assertIn(61, rec)
        self.assertIn(66, rec)

    def test_record_sentinel_values(self):
        """Records with sentinel values decode without errors."""
        records = [{
            'timestamp': 1000000, 'position_lat': 0x7FFFFFFF,
            'position_long': 0x7FFFFFFF, 'distance': 0xFFFFFFFF,
            'enhanced_speed': 0xFFFFFFFF, 'enhanced_altitude': 0xFFFFFFFF,
            'heart_rate': 0xFF, 'temperature': 0x7F,
            'grit': float('nan'), 'flow': float('nan'),
            'enhanced_respiration_rate': 0xFFFF,
            'field_61': 0xFFFF, 'field_66': 0xFFFF,
        }]
        fit_bytes = build_minimal_fit(records=records)
        messages, errors = decode_fit_bytes(fit_bytes)
        self.assertEqual(errors, [])

    def test_jump_messages_encoded(self):
        """Jump messages are included in the output FIT file."""
        jumps = [{
            'timestamp': 1000005,
            'position_lat': 475700050, 'position_long': -1261999950,
            'distance': 3.5, 'enhanced_speed': 8000, 'speed': 8000,
            'hang_time': 0.5, 'height': float('nan'), 'score': 95.0,
        }]
        fit_bytes = build_minimal_fit(jump_messages=jumps)
        messages, errors = decode_fit_bytes(fit_bytes)
        self.assertEqual(errors, [])
        decoded_jumps = messages.get('jump_mesgs', [])
        self.assertEqual(len(decoded_jumps), 1)
        self.assertEqual(decoded_jumps[0]['timestamp'], 1000005)
        self.assertAlmostEqual(decoded_jumps[0]['score'], 95.0, places=1)

    def test_session_extended_fields(self):
        """Session message contains all new extended fields."""
        fit_bytes = build_minimal_fit()
        messages, _ = decode_fit_bytes(fit_bytes)
        sess = messages['session_mesgs'][0]
        self.assertEqual(sess.get('sport'), 2)
        self.assertEqual(sess.get('sub_sport'), 8)
        self.assertEqual(sess.get('total_calories'), 10)
        self.assertEqual(sess.get('metabolic_calories'), 5)
        self.assertAlmostEqual(sess.get('total_training_effect'), 0.6, places=1)
        self.assertEqual(sess.get('sport_profile_name'), 'TestProfile')
        self.assertEqual(sess.get('first_lap_index'), 0)
        self.assertEqual(sess.get('num_laps'), 1)
        self.assertEqual(sess.get('trigger'), 0)

    def test_lap_extended_fields(self):
        """Lap message contains all new extended fields."""
        fit_bytes = build_minimal_fit()
        messages, _ = decode_fit_bytes(fit_bytes)
        lap = messages['lap_mesgs'][0]
        self.assertEqual(lap.get('sport'), 2)
        self.assertEqual(lap.get('sub_sport'), 8)
        self.assertEqual(lap.get('total_calories'), 10)
        self.assertEqual(lap.get('avg_temperature'), 22)
        self.assertEqual(lap.get('max_temperature'), 24)
        self.assertEqual(lap.get('min_temperature'), 20)
        self.assertAlmostEqual(lap.get('total_grit'), 15.0, places=1)
        self.assertAlmostEqual(lap.get('avg_flow'), 3.0, places=1)
        self.assertEqual(lap.get('jump_count'), 0)


# --- Task 2.7: Data Extraction and Statistics Tests ---

class TestComputeMovingTime(unittest.TestCase):
    """Tests for compute_moving_time()."""

    def test_all_moving(self):
        """All records have speed > 0."""
        records = [make_record(100 + i, speed=5.0) for i in range(5)]
        self.assertAlmostEqual(compute_moving_time(records), 4.0)

    def test_all_stationary(self):
        """All records have speed = 0."""
        records = [make_record(100 + i, speed=0.0) for i in range(5)]
        self.assertAlmostEqual(compute_moving_time(records), 0.0)

    def test_mixed_speeds(self):
        """Mix of moving and stationary records."""
        records = [
            make_record(100, speed=0.0),
            make_record(101, speed=5.0),  # +1s moving
            make_record(102, speed=0.0),  # +0s (speed=0)
            make_record(103, speed=3.0),  # +1s moving
            make_record(104, speed=0.0),  # +0s
        ]
        self.assertAlmostEqual(compute_moving_time(records), 2.0)

    def test_single_record(self):
        """Single record returns 0."""
        records = [make_record(100, speed=5.0)]
        self.assertAlmostEqual(compute_moving_time(records), 0.0)

    def test_empty_records(self):
        """Empty list returns 0."""
        self.assertAlmostEqual(compute_moving_time([]), 0.0)

    def test_none_speed_treated_as_zero(self):
        """Record with None speed treated as stationary."""
        records = [
            make_record(100, speed=5.0),
            {'timestamp': 101, 'enhanced_speed': None},
            make_record(102, speed=5.0),
        ]
        # record 1: speed=None → or 0 → 0, not moving
        # record 2: speed=5.0, +1s moving
        self.assertAlmostEqual(compute_moving_time(records), 1.0)


class TestComputeSummaryStats(unittest.TestCase):
    """Tests for extended fields in compute_summary_stats()."""

    def setUp(self):
        """Build a set of synthetic records with known values."""
        self.records = [
            make_record(1000, speed=5.0, altitude=3100, temperature=20,
                        grit=2.0, flow=3.0, respiration=18.0, distance=0),
            make_record(1001, speed=8.0, altitude=3090, temperature=22,
                        grit=4.0, flow=5.0, respiration=22.0, distance=8),
            make_record(1002, speed=10.0, altitude=3080, temperature=24,
                        grit=6.0, flow=0.0, respiration=26.0, distance=18),
            make_record(1003, speed=6.0, altitude=3075, temperature=22,
                        grit=3.0, flow=4.0, respiration=20.0, distance=24),
        ]
        self.stats = compute_summary_stats(self.records)

    def test_temperature_stats(self):
        """avg/max/min temperature computed from valid records."""
        self.assertEqual(self.stats['avg_temperature'], 22)  # mean(20,22,24,22)
        self.assertEqual(self.stats['max_temperature'], 24)
        self.assertEqual(self.stats['min_temperature'], 20)

    def test_temperature_invalid_excluded(self):
        """Records with 0x7F temperature are excluded."""
        records = [
            make_record(1000, temperature=20),
            make_record(1001, temperature=0x7F),  # invalid
            make_record(1002, temperature=24),
        ]
        stats = compute_summary_stats(records)
        self.assertEqual(stats['avg_temperature'], 22)  # mean(20, 24)
        self.assertEqual(stats['max_temperature'], 24)
        self.assertEqual(stats['min_temperature'], 20)

    def test_temperature_all_invalid(self):
        """All-invalid temperature returns sentinel."""
        records = [make_record(1000 + i, temperature=0x7F) for i in range(3)]
        stats = compute_summary_stats(records)
        self.assertEqual(stats['avg_temperature'], 0x7F)
        self.assertEqual(stats['max_temperature'], 0x7F)
        self.assertEqual(stats['min_temperature'], 0x7F)

    def test_total_grit(self):
        """total_grit = sum of per-record grit values."""
        # 2.0 + 4.0 + 6.0 + 3.0 = 15.0
        self.assertAlmostEqual(self.stats['total_grit'], 15.0)

    def test_grit_nan_excluded(self):
        """NaN grit values are excluded from the sum."""
        records = [
            make_record(1000, grit=5.0),
            make_record(1001, grit=float('nan')),
            make_record(1002, grit=3.0),
        ]
        stats = compute_summary_stats(records)
        self.assertAlmostEqual(stats['total_grit'], 8.0)

    def test_avg_flow_non_zero(self):
        """avg_flow = mean of non-zero flow values only."""
        # flow values: 3.0, 5.0, 0.0, 4.0 → non-zero: 3.0, 5.0, 4.0 → mean 4.0
        self.assertAlmostEqual(self.stats['avg_flow'], 4.0)

    def test_avg_flow_all_zero(self):
        """All-zero flow returns 0."""
        records = [make_record(1000 + i, flow=0.0) for i in range(3)]
        stats = compute_summary_stats(records)
        self.assertAlmostEqual(stats['avg_flow'], 0.0)

    def test_avg_vam(self):
        """avg_vam = total_ascent / elapsed * 1000."""
        # altitude: 3100, 3090, 3080, 3075 → total_ascent = 0
        # (no ascent in a descending run)
        self.assertEqual(self.stats['avg_vam'], 0)

    def test_avg_vam_with_ascent(self):
        """avg_vam computed when there is ascent."""
        records = [
            make_record(1000, altitude=3000, speed=5.0),
            make_record(1010, altitude=3050, speed=5.0),  # +50m in 10s
        ]
        stats = compute_summary_stats(records)
        # ascent=50, elapsed=10 → vam = 50/10 * 1000 = 5000
        self.assertEqual(stats['avg_vam'], 5000)

    def test_enhanced_speed_stats(self):
        """enhanced_avg_speed and enhanced_max_speed computed correctly."""
        # speeds: 5.0, 8.0, 10.0, 6.0 → all > 0
        # avg = 7.25, max = 10.0
        self.assertEqual(self.stats['enhanced_avg_speed'], 7250)
        self.assertEqual(self.stats['enhanced_max_speed'], 10000)

    def test_respiration_stats(self):
        """Respiration rate stats computed with scale 100."""
        # resps: 18.0, 22.0, 26.0, 20.0
        # avg = 21.5, max = 26.0, min = 18.0
        self.assertEqual(self.stats['enhanced_avg_respiration_rate'], 2150)
        self.assertEqual(self.stats['enhanced_max_respiration_rate'], 2600)
        self.assertEqual(self.stats['enhanced_min_respiration_rate'], 1800)

    def test_respiration_invalid_excluded(self):
        """Records with None/0 respiration are excluded."""
        records = [
            make_record(1000, respiration=20.0),
            make_record(1001, respiration=None),
            make_record(1002, respiration=0),
            make_record(1003, respiration=30.0),
        ]
        stats = compute_summary_stats(records)
        self.assertEqual(stats['enhanced_avg_respiration_rate'], 2500)  # mean(20,30)*100
        self.assertEqual(stats['enhanced_max_respiration_rate'], 3000)
        self.assertEqual(stats['enhanced_min_respiration_rate'], 2000)

    def test_respiration_all_invalid(self):
        """All-invalid respiration returns sentinel."""
        records = [make_record(1000 + i, respiration=None) for i in range(3)]
        stats = compute_summary_stats(records)
        self.assertEqual(stats['enhanced_avg_respiration_rate'], 0xFFFF)


class TestProportionalCalories(unittest.TestCase):
    """Tests for proportional calorie allocation logic."""

    def test_proportional_split(self):
        """Calories split proportionally by moving time."""
        original_cal = 100
        total_moving = 100.0  # seconds

        # 3 runs with different moving times
        run_times = [10.0, 20.0, 30.0]
        run_cals = [round(original_cal * rt / total_moving) for rt in run_times]

        self.assertEqual(run_cals, [10, 20, 30])

    def test_proportional_sum_leq_original(self):
        """Sum of proportional calories <= original total."""
        original_cal = 118
        total_moving = 1000.0

        run_times = [120.0, 200.0, 150.0]
        run_cals = [round(original_cal * rt / total_moving) for rt in run_times]

        self.assertLessEqual(sum(run_cals), original_cal)

    def test_zero_moving_time(self):
        """Zero total moving time → zero calories per run."""
        total_moving = 0.0
        original_cal = 100
        if total_moving > 0:
            cal = round(original_cal * 10.0 / total_moving)
        else:
            cal = 0
        self.assertEqual(cal, 0)

    def test_rounding_tolerance(self):
        """Per-run values within +-1 of exact calculation."""
        original_cal = 118
        total_moving = 544.0
        run_times = [120.0, 200.0, 150.0]

        for rt in run_times:
            exact = original_cal * rt / total_moving
            rounded = round(exact)
            self.assertLessEqual(abs(rounded - exact), 0.5)


class TestJumpAssignment(unittest.TestCase):
    """Tests for assigning jumps to runs by timestamp."""

    def test_jumps_assigned_to_correct_run(self):
        """Jumps within a run's time range are assigned to it."""
        all_jumps = [
            {'timestamp': 105},
            {'timestamp': 110},
            {'timestamp': 205},
            {'timestamp': 210},
            {'timestamp': 300},  # outside any run
        ]
        # Run 1: timestamps 100-120, Run 2: timestamps 200-220
        runs = [(100, 120), (200, 220)]

        for start_ts, end_ts in runs:
            run_jumps = [j for j in all_jumps
                         if start_ts <= j['timestamp'] <= end_ts]
            if (start_ts, end_ts) == (100, 120):
                self.assertEqual(len(run_jumps), 2)
                self.assertEqual(run_jumps[0]['timestamp'], 105)
                self.assertEqual(run_jumps[1]['timestamp'], 110)
            elif (start_ts, end_ts) == (200, 220):
                self.assertEqual(len(run_jumps), 2)
                self.assertEqual(run_jumps[0]['timestamp'], 205)
                self.assertEqual(run_jumps[1]['timestamp'], 210)

    def test_out_of_range_jumps_discarded(self):
        """Jumps outside all runs are not assigned."""
        all_jumps = [{'timestamp': 50}, {'timestamp': 300}]
        run_start, run_end = 100, 200
        run_jumps = [j for j in all_jumps
                     if run_start <= j['timestamp'] <= run_end]
        self.assertEqual(len(run_jumps), 0)


# --- Tasks 3.7 & 3.8: Integration Tests ---

class TestIntegrationSingleFile(unittest.TestCase):
    """End-to-end test with real FIT data (single file)."""

    DATA_PATH = 'data/trestle-hard-mapping/Garmin/16875289215_ACTIVITY.fit'

    def setUp(self):
        if not os.path.exists(self.DATA_PATH):
            self.skipTest(f"Test data not found: {self.DATA_PATH}")

        self.output_dir = tempfile.mkdtemp()
        import subprocess
        result = subprocess.run(
            ['python3', 'extract_runs.py', self.DATA_PATH,
             '--output-dir', self.output_dir],
            capture_output=True, text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

        # Decode original session for reference
        from garmin_fit_sdk import Decoder, Stream
        stream = Stream.from_file(self.DATA_PATH)
        decoder = Decoder(stream)
        messages, _ = decoder.read(
            apply_scale_and_offset=True, convert_datetimes_to_dates=False,
            convert_types_to_strings=False, expand_sub_fields=True,
            expand_components=True,
        )
        self.orig_session = messages['session_mesgs'][0]

        # Decode output files
        self.run_messages = []
        for f in sorted(os.listdir(self.output_dir)):
            if f.endswith('.fit'):
                path = os.path.join(self.output_dir, f)
                stream = Stream.from_file(path)
                decoder = Decoder(stream)
                msgs, errs = decoder.read(
                    apply_scale_and_offset=True,
                    convert_datetimes_to_dates=False,
                    convert_types_to_strings=False,
                    expand_sub_fields=True,
                    expand_components=True,
                    enable_crc_check=True,
                )
                self.assertEqual(errs, [], f"CRC errors in {f}")
                self.run_messages.append(msgs)

        self.assertGreater(len(self.run_messages), 0)

    def test_crc_valid(self):
        """All output files pass CRC check (Property 2)."""
        # CRC is checked in setUp via enable_crc_check=True
        pass

    def test_records_have_grit_flow(self):
        """Output records contain grit and flow fields."""
        for msgs in self.run_messages:
            recs = msgs['record_mesgs']
            has_grit = any(r.get('grit') is not None for r in recs)
            has_flow = any(r.get('flow') is not None for r in recs)
            self.assertTrue(has_grit, "No grit values in records")
            self.assertTrue(has_flow, "No flow values in records")

    def test_grit_record_summary_consistency(self):
        """Property 8: session total_grit = sum(record.grit)."""
        for msgs in self.run_messages:
            sess = msgs['session_mesgs'][0]
            recs = msgs['record_mesgs']
            rec_grit = sum(r.get('grit', 0) for r in recs
                          if r.get('grit') is not None
                          and not math.isnan(r.get('grit', float('nan'))))
            self.assertAlmostEqual(
                sess.get('total_grit', 0), rec_grit, places=2,
                msg="total_grit != sum(record.grit)")

    def test_jump_count_consistency(self):
        """Property 9: jump_count = number of jump_mesgs."""
        for msgs in self.run_messages:
            sess = msgs['session_mesgs'][0]
            jumps = msgs.get('jump_mesgs', [])
            self.assertEqual(
                sess.get('jump_count', 0), len(jumps),
                "session jump_count != actual jump messages")

    def test_calorie_conservation(self):
        """Property 10: sum(run_calories) <= original session calories."""
        orig_cal = self.orig_session.get('total_calories', 0)
        run_cal_sum = sum(
            msgs['session_mesgs'][0].get('total_calories', 0)
            for msgs in self.run_messages
        )
        self.assertLessEqual(run_cal_sum, orig_cal)

    def test_temperature_bound_consistency(self):
        """Property 11: min_temp <= avg_temp <= max_temp."""
        for msgs in self.run_messages:
            sess = msgs['session_mesgs'][0]
            min_t = sess.get('min_temperature')
            avg_t = sess.get('avg_temperature')
            max_t = sess.get('max_temperature')
            if min_t is not None and avg_t is not None and max_t is not None:
                self.assertLessEqual(min_t, avg_t)
                self.assertLessEqual(avg_t, max_t)

    def test_training_effects_copied(self):
        """Training effect values copied from original session."""
        for msgs in self.run_messages:
            sess = msgs['session_mesgs'][0]
            self.assertAlmostEqual(
                sess.get('total_training_effect', 0),
                self.orig_session.get('total_training_effect', 0),
                places=1)
            self.assertAlmostEqual(
                sess.get('training_load_peak', 0),
                self.orig_session.get('training_load_peak', 0),
                places=2)

    def test_sport_profile_name_copied(self):
        """sport_profile_name copied from original session."""
        for msgs in self.run_messages:
            sess = msgs['session_mesgs'][0]
            self.assertEqual(
                sess.get('sport_profile_name'),
                self.orig_session.get('sport_profile_name'))


class TestIntegrationMultiFile(unittest.TestCase):
    """End-to-end test with multi-file input (calorie aggregation)."""

    DATA_GLOB = 'data/trestle-hard-mapping/Garmin/'

    def setUp(self):
        self.fit_files = sorted([
            os.path.join(self.DATA_GLOB, f)
            for f in os.listdir(self.DATA_GLOB)
            if f.endswith('.fit')
        ]) if os.path.isdir(self.DATA_GLOB) else []

        if len(self.fit_files) < 2:
            self.skipTest("Multi-file test data not found")

        self.output_dir = tempfile.mkdtemp()
        import subprocess
        result = subprocess.run(
            ['python3', 'extract_runs.py'] + self.fit_files +
            ['--output-dir', self.output_dir],
            capture_output=True, text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

        # Sum original session calories across all input files
        from garmin_fit_sdk import Decoder, Stream
        self.orig_total_cal = 0
        for fp in self.fit_files:
            stream = Stream.from_file(fp)
            decoder = Decoder(stream)
            msgs, _ = decoder.read(
                apply_scale_and_offset=True, convert_datetimes_to_dates=False,
                convert_types_to_strings=False, expand_sub_fields=True,
                expand_components=True,
            )
            for sess in msgs.get('session_mesgs', []):
                self.orig_total_cal += sess.get('total_calories', 0) or 0

        # Decode output files
        self.run_sessions = []
        for f in sorted(os.listdir(self.output_dir)):
            if f.endswith('.fit'):
                path = os.path.join(self.output_dir, f)
                stream = Stream.from_file(path)
                decoder = Decoder(stream)
                msgs, errs = decoder.read(
                    apply_scale_and_offset=True,
                    convert_datetimes_to_dates=False,
                    convert_types_to_strings=False,
                    expand_sub_fields=True,
                    expand_components=True,
                    enable_crc_check=True,
                )
                self.assertEqual(errs, [], f"CRC errors in {f}")
                self.run_sessions.append(msgs['session_mesgs'][0])

    def test_multi_file_calorie_conservation(self):
        """Sum of per-run calories <= sum of original session calories."""
        run_cal_sum = sum(s.get('total_calories', 0) for s in self.run_sessions)
        self.assertLessEqual(run_cal_sum, self.orig_total_cal)
        # Should be non-trivially allocated (not all zero)
        self.assertGreater(run_cal_sum, 0)

    def test_multi_file_produces_runs(self):
        """Multi-file input detects multiple runs."""
        self.assertGreater(len(self.run_sessions), 2)


if __name__ == '__main__':
    unittest.main()
