# FIT File Time Shift Requirements

> **Status**: draft
> **Depends on**: none
> **Domain**: infrastructure
> **Keywords**: garmin, fit, timestamp, time-shift, cycling, binary, crc, cli
> **Provides**: timestamp-shifting, fit-binary-modification, fit-crc-recalculation, in-place-byte-patching
> **Implemented**: shift_time.py, fit_binary.py
>
> Shift all timestamps in a Garmin FIT file to a new starting time, preserving all data fields and producing a CRC-valid output importable to Garmin Connect and Strava.

## Introduction

Garmin bike computers record ride data in FIT (Flexible and Interoperable Data Transfer) binary files. Each file contains timestamped GPS trackpoints, session summaries, lap data, device info, and events. The timestamps are stored as uint32 values representing seconds since the FIT epoch (December 31, 1989 00:00:00 UTC).

There are scenarios where a user needs to change when a ride appears to have occurred -- for example, re-dating a test ride for presentation purposes or correcting a misconfigured device clock. This requires shifting every timestamp in the file by a uniform delta while preserving the file's binary structure and all non-timestamp data, including unknown or proprietary Garmin fields that third-party encoders cannot handle.

The shift is specified as a new start time rather than a raw delta. The script computes the difference between the original earliest timestamp and the desired new start, then applies that delta to every timestamp field. The output must be a valid FIT file with correct CRC checksums, suitable for import into Garmin Connect, Strava, or any platform that accepts FIT files.

This tool operates at the raw binary level using the `fit_binary` module rather than decoding and re-encoding through a third-party library. This design choice ensures perfect preservation of all data, including proprietary Garmin fields that no Python FIT encoder can reproduce.

## Glossary

- **FIT_File**: A binary file following the Garmin FIT (Flexible and Interoperable Data Transfer) protocol, containing sport/fitness data.
- **FIT_Epoch**: The time reference for FIT timestamps: December 31, 1989, 00:00:00 UTC. FIT timestamps are uint32 seconds since this epoch.
- **FIT_Timestamp**: A uint32 value representing seconds since FIT_Epoch. Field definition number 253 in the FIT protocol.
- **Compressed_Timestamp**: A FIT record header encoding where bit 7 = 1 and bits 4-0 carry a 5-bit offset (0-31 seconds) from the most recent reference timestamp. Used to reduce file size.
- **CRC-16**: A 16-bit cyclic redundancy check using polynomial 0xCC01, used in FIT files for both the header (bytes 12-13) and file trailer (last 2 bytes).
- **Definition_Message**: A FIT binary record that declares the structure (field IDs, sizes, types, endianness) of subsequent data messages sharing the same local message type.
- **Data_Message**: A FIT binary record containing field values laid out according to its corresponding Definition_Message.
- **Byte_Order**: The endianness of multi-byte values in a FIT data message, specified in its Definition_Message (0 = little-endian, 1 = big-endian).

## Requirements

### Requirement 1: CLI Interface

**User Story:** As a user, I want to specify an input FIT file, a new start time, and optionally an output path, so that I can time-shift a ride with a single command.

#### Acceptance Criteria

1. THE script SHALL accept a positional argument for the input FIT file path.
2. THE script SHALL accept a required `--new-start` argument in ISO 8601 format with timezone (e.g., `2026-03-20T14:15:00-04:00`).
3. WHEN `--new-start` is provided without a timezone, THE script SHALL default to UTC.
4. THE script SHALL accept an optional `--output` argument for the output FIT file path.
5. WHEN `--output` is not provided, THE script SHALL derive the output filename by inserting `_shifted` before the `.fit` extension (e.g., `foo.fit` becomes `foo_shifted.fit`).
6. WHEN the input file does not exist, THE script SHALL print an error to stderr and exit with code 1.
7. WHEN `--new-start` is not a valid ISO 8601 string, THE script SHALL print an error to stderr and exit with code 1.

### Requirement 2: Original Start Time Discovery

**User Story:** As a user, I want the script to automatically determine the original start time from the file, so that I only need to specify the desired new start time.

#### Acceptance Criteria

1. THE script SHALL scan all parsed data records for timestamps, including both normal timestamps (field #253) and Compressed_Timestamps.
2. THE script SHALL use the minimum of all discovered timestamps as the original start time.
3. WHEN no timestamps are found in the file, THE script SHALL print an error to stderr and exit with code 1.

### Requirement 3: Timestamp Field Identification

**User Story:** As a user, I want every timestamp in the file to be shifted, so that session summaries, lap data, events, and device info all reflect the new time.

#### Acceptance Criteria

1. THE script SHALL shift field #253 (timestamp) in all message types that contain it.
2. THE script SHALL shift field #4 (time_created) in File ID messages (global message #0).
3. THE script SHALL shift field #2 (start_time) in Session (global #18) and Lap (global #19) messages.
4. THE script SHALL shift field #5 (local_timestamp) in Activity messages (global #34).
5. THE script SHALL only shift uint32 (4-byte) fields with valid values (not `0xFFFFFFFF` and not `0`).
6. THE script SHALL read each timestamp using the Byte_Order specified in the record's Definition_Message.

### Requirement 4: Delta Application

**User Story:** As a user, I want the delta applied uniformly and safely, so that no timestamp is corrupted by underflow or overflow.

#### Acceptance Criteria

1. THE script SHALL compute `delta = new_start_fit - original_start` where both values are FIT_Timestamps.
2. THE script SHALL add delta to every identified timestamp field value.
3. WHEN a shifted value would be negative, THE script SHALL clamp to 0 and print a warning to stderr.
4. WHEN a shifted value would exceed `0xFFFFFFFF`, THE script SHALL clamp to `0xFFFFFFFF` and print a warning to stderr.
5. THE script SHALL write each shifted value using the Byte_Order from the record's Definition_Message.

### Requirement 5: Compressed Timestamp Handling

**User Story:** As a user, I want compressed timestamps to remain valid after shifting, so that the file is correctly parsed by any FIT decoder.

#### Acceptance Criteria

1. THE script SHALL NOT modify compressed timestamp record header bytes directly.
2. THE script SHALL shift all reference timestamps (field #253) that compressed timestamps derive from, so that the 5-bit offsets remain valid relative to the shifted references.
3. THE script SHALL document that if the delta is not a multiple of 32 seconds, compressed timestamps may be off by up to 31 seconds.

### Requirement 6: CRC Recalculation

**User Story:** As a user, I want the output file to have valid CRCs, so that it is accepted by Garmin Connect, Strava, and other platforms.

#### Acceptance Criteria

1. WHEN the FIT header is 14 bytes, THE script SHALL recalculate the header CRC (bytes 12-13) as CRC-16 of bytes 0-11.
2. THE script SHALL recalculate the file CRC (last 2 bytes) as CRC-16 of all bytes from byte 0 through the end of the data records section.
3. THE output file SHALL pass CRC validation by the official `garmin-fit-sdk` Decoder with `enable_crc_check=True`.

### Requirement 7: Data Preservation

**User Story:** As a user, I want all non-timestamp data preserved exactly, so that GPS tracks, sensor data, and device info are identical to the original.

#### Acceptance Criteria

1. THE script SHALL NOT modify the file structure (number of records, record sizes, field layouts, definition messages).
2. THE script SHALL preserve all unknown and proprietary Garmin fields byte-for-byte.
3. THE script SHALL operate on a mutable copy of the original bytes, modifying only timestamp field values and CRC fields.

### Requirement 8: User Feedback

**User Story:** As a user, I want to see a summary of what was changed, so that I can verify the operation.

#### Acceptance Criteria

1. THE script SHALL print the original start time in ISO 8601 format.
2. THE script SHALL print the new start time in ISO 8601 format.
3. THE script SHALL print the delta in seconds and hours.
4. THE script SHALL print the number of timestamp fields shifted.
5. THE script SHALL print the output file path.

## Diagrams

### Component Diagram

```mermaid
graph TD
    CLI["shift_time.py<br/>CLI + Orchestration"]
    FB["fit_binary.py<br/>FIT Binary Parser"]
    CRC["fit_binary.crc16<br/>CRC-16 Calculator"]
    TS["fit_binary<br/>Timestamp Utilities"]

    CLI -->|"parse_fit_file()"| FB
    CLI -->|"find_timestamp_offsets()"| FB
    CLI -->|"recalculate CRCs"| CRC
    CLI -->|"datetime_to_fit_timestamp()"| TS

    INPUT["Input FIT File"] -->|"read bytes"| CLI
    CLI -->|"write bytes"| OUTPUT["Output FIT File"]
```

### Data Flow

```mermaid
flowchart LR
    A["Read FIT bytes"] --> B["Parse binary<br/>structure"]
    B --> C["Find min timestamp<br/>= original start"]
    C --> D["Compute delta<br/>= new - original"]
    D --> E["Find all timestamp<br/>byte offsets"]
    E --> F["Apply delta<br/>in-place"]
    F --> G["Recalculate<br/>header CRC"]
    G --> H["Recalculate<br/>file CRC"]
    H --> I["Write output"]
```

## Constraints

- Must use the `fit_binary` module for parsing and timestamp discovery; must NOT use `garmin-fit-sdk` for writing (it has no Python encoder).
- Must operate at the raw byte level to preserve unknown/proprietary Garmin fields.
- Must not change file structure (record count, sizes, field layouts) -- only modify timestamp values and CRC fields.
- Must use Python standard library only (plus local `fit_binary` module). No additional PyPI dependencies.
- Must support both little-endian and big-endian FIT files (read Byte_Order from definition messages).

## Correctness Properties

### Property 1: Uniform Delta

*For any* FIT file with N timestamp fields, all N shifted values shall equal their original value plus the same integer delta.
**Validates: Requirements 3.1-3.4, 4.1-4.2**

### Property 2: CRC Validity

*For any* output file produced by the script, the `garmin-fit-sdk` Decoder with `enable_crc_check=True` shall decode it without CRC errors.
**Validates: Requirements 6.1-6.3**

### Property 3: Structure Preservation

*For any* input FIT file, the output file shall have identical byte length, identical record count, and identical field layouts (only timestamp values and CRC bytes differ).
**Validates: Requirements 7.1-7.3**

### Property 4: Clamping Safety

*For any* timestamp value where `original + delta < 0` or `original + delta > 0xFFFFFFFF`, the output value shall be 0 or `0xFFFFFFFF` respectively, with a warning emitted.
**Validates: Requirements 4.3-4.4**

### Property 5: Roundtrip Consistency

*For any* FIT file shifted by delta D and then shifted by delta -D, all timestamp fields shall equal their original values (within the compressed timestamp tolerance of up to 31 seconds).
**Validates: Requirements 3.1-3.6, 4.1-4.5, 5.1-5.2**

### Property 6: Byte Order Fidelity

*For any* FIT file containing big-endian definition messages, the script shall read and write timestamp values using big-endian byte order for those records.
**Validates: Requirements 3.6, 4.5**

## Out of Scope

- Modifying non-timestamp fields (GPS coordinates, speed, elevation, heart rate, etc.)
- Merging or splitting FIT files
- Converting between FIT and other formats (GPX, TCX)
- Validating FIT file semantic correctness beyond CRC (e.g., timestamp ordering)
- Re-encoding compressed timestamps to eliminate the 31-second tolerance
- GUI or interactive mode
- Batch processing of multiple FIT files in a single invocation
