#!/usr/bin/env python3
"""Shift all timestamps in a Garmin FIT file by a time delta.

Reads a FIT file, computes the delta between the original start time
and a user-specified new start time, applies that delta to every
timestamp in the file, and writes the result.

Usage:
    python shift_time.py input.fit --new-start "2026-03-20T14:15:00-04:00"
    python shift_time.py input.fit --new-start "2026-03-20T14:15:00-04:00" --output output.fit
"""

import argparse
import os
import struct
import sys
from datetime import datetime, timezone

from fit_binary import (
    crc16,
    datetime_to_fit_timestamp,
    find_timestamp_offsets,
    fit_timestamp_to_datetime,
    parse_fit_file,
    FIELD_TIMESTAMP,
)


def make_output_filename(input_path):
    """Derive output filename by inserting _shifted before .fit extension."""
    base, ext = os.path.splitext(input_path)
    return f"{base}_shifted{ext}"


def shift_fit_file(input_path, new_start_dt, output_path):
    """Shift all timestamps in a FIT file to align with a new start time."""
    with open(input_path, 'rb') as f:
        original = f.read()

    data = bytearray(original)
    fit = parse_fit_file(data)

    # Find the original start time (earliest timestamp in the file)
    all_ts = []
    for record in fit.records:
        if record.compressed_timestamp is not None:
            all_ts.append(record.compressed_timestamp)
        elif record.has_field(FIELD_TIMESTAMP):
            ts = record.get_field_value(FIELD_TIMESTAMP)
            if ts is not None and ts != 0xFFFFFFFF and ts > 0:
                all_ts.append(ts)

    if not all_ts:
        print("Error: no timestamps found in FIT file", file=sys.stderr)
        sys.exit(1)

    original_start = min(all_ts)
    new_start_fit = datetime_to_fit_timestamp(new_start_dt)
    delta = new_start_fit - original_start

    original_start_dt = fit_timestamp_to_datetime(original_start)
    print(f"Original start: {original_start_dt.isoformat()}")
    print(f"New start:      {new_start_dt.isoformat()}")
    print(f"Delta:          {delta} seconds ({delta / 3600:.2f} hours)")

    # Find all timestamp byte offsets and shift them
    ts_offsets = find_timestamp_offsets(fit, data)
    print(f"Shifting {len(ts_offsets)} timestamp fields...")

    for offset, size, current_val, bo in ts_offsets:
        new_val = current_val + delta
        if new_val < 0:
            print(f"Warning: timestamp at offset {offset} would become negative "
                  f"({current_val} + {delta} = {new_val}), clamping to 0",
                  file=sys.stderr)
            new_val = 0
        elif new_val > 0xFFFFFFFF:
            print(f"Warning: timestamp at offset {offset} would overflow uint32 "
                  f"({current_val} + {delta} = {new_val}), clamping to max",
                  file=sys.stderr)
            new_val = 0xFFFFFFFF
        struct.pack_into(f'{bo}I', data, offset, new_val)

    # Handle compressed timestamps in record headers.
    # Compressed timestamps encode a 5-bit offset from a reference.
    # Since we shifted all reference timestamps (field 253) by the same delta,
    # the 5-bit offsets relative to those references remain valid.
    # No changes needed for compressed timestamp headers.

    # Recalculate header CRC (if header is 14 bytes)
    if fit.header.header_size >= 14:
        header_crc = crc16(data[:12])
        struct.pack_into('<H', data, 12, header_crc)

    # Recalculate file CRC (last 2 bytes)
    file_data = data[:fit.header.header_size + fit.header.data_size]
    file_crc = crc16(file_data)
    crc_offset = fit.header.header_size + fit.header.data_size
    struct.pack_into('<H', data, crc_offset, file_crc)

    with open(output_path, 'wb') as f:
        f.write(data)

    print(f"Written to: {output_path}")


def main():
    parser = argparse.ArgumentParser(
        description="Shift all timestamps in a FIT file to a new start time."
    )
    parser.add_argument(
        'input',
        help="Input FIT file path"
    )
    parser.add_argument(
        '--new-start',
        required=True,
        help="New start time in ISO 8601 format (e.g., 2026-03-20T14:15:00-04:00)"
    )
    parser.add_argument(
        '--output',
        help="Output FIT file path (default: input_shifted.fit)"
    )

    args = parser.parse_args()

    # Parse the new start time
    try:
        new_start_dt = datetime.fromisoformat(args.new_start)
    except ValueError as e:
        print(f"Error: invalid ISO 8601 timestamp: {e}", file=sys.stderr)
        sys.exit(1)

    # Ensure timezone-aware (default to UTC if not specified)
    if new_start_dt.tzinfo is None:
        new_start_dt = new_start_dt.replace(tzinfo=timezone.utc)

    output_path = args.output or make_output_filename(args.input)

    if not os.path.isfile(args.input):
        print(f"Error: input file not found: {args.input}", file=sys.stderr)
        sys.exit(1)

    shift_fit_file(args.input, new_start_dt, output_path)


if __name__ == '__main__':
    main()
