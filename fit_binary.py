"""Low-level FIT binary protocol parser, encoder, and utilities.

Handles reading and writing Garmin FIT files at the binary level,
preserving all data including unknown/proprietary fields.
"""

import struct
from datetime import datetime, timezone

# FIT epoch: December 31, 1989, 00:00:00 UTC
FIT_EPOCH_OFFSET = 631065600  # seconds between Unix epoch and FIT epoch

# CRC-16 lookup table (polynomial 0xCC01)
_CRC_TABLE = [
    0x0000, 0xCC01, 0xD801, 0x1400, 0xF001, 0x3C00, 0x2800, 0xE401,
    0xA001, 0x6C00, 0x7800, 0xB401, 0x5000, 0x9C01, 0x8801, 0x4400,
]


def crc16(data, crc=0):
    """Calculate CRC-16 for FIT files using nibble-based lookup."""
    for byte in data:
        # Low nibble
        tmp = _CRC_TABLE[crc & 0xF]
        crc = (crc >> 4) & 0x0FFF
        crc = crc ^ tmp ^ _CRC_TABLE[byte & 0xF]
        # High nibble
        tmp = _CRC_TABLE[crc & 0xF]
        crc = (crc >> 4) & 0x0FFF
        crc = crc ^ tmp ^ _CRC_TABLE[(byte >> 4) & 0xF]
    return crc


def fit_timestamp_to_datetime(fit_ts):
    """Convert a FIT timestamp (seconds since FIT epoch) to a datetime."""
    return datetime.fromtimestamp(fit_ts + FIT_EPOCH_OFFSET, tz=timezone.utc)


def datetime_to_fit_timestamp(dt):
    """Convert a datetime to a FIT timestamp (seconds since FIT epoch)."""
    return int(dt.timestamp()) - FIT_EPOCH_OFFSET


# Base type sizes (index = base_type & 0x1F)
BASE_TYPE_SIZES = {
    0: 1,   # enum
    1: 1,   # sint8
    2: 1,   # uint8
    3: 2,   # sint16
    4: 2,   # uint16
    5: 4,   # sint32
    6: 4,   # uint32
    7: 1,   # string (per char)
    8: 4,   # float32
    9: 8,   # float64
    10: 1,  # uint8z
    11: 2,  # uint16z
    12: 4,  # uint32z
    13: 1,  # byte
    14: 8,  # sint64
    15: 8,  # uint64
    16: 8,  # uint64z
}

# FIT message global IDs for known message types
MESG_FILE_ID = 0
MESG_EVENT = 21
MESG_RECORD = 20
MESG_LAP = 19
MESG_SESSION = 18
MESG_ACTIVITY = 34
MESG_DEVICE_INFO = 23
MESG_FILE_CREATOR = 49
MESG_SPORT = 12
MESG_JUMP = 285

# Well-known field numbers
FIELD_TIMESTAMP = 253
FIELD_FILE_ID_TIME_CREATED = 4
FIELD_FILE_ID_TYPE = 0
FIELD_FILE_ID_MANUFACTURER = 1
FIELD_FILE_ID_PRODUCT = 2
FIELD_FILE_ID_SERIAL_NUMBER = 3

# Fields that contain FIT timestamps (uint32, seconds since FIT epoch).
# Keyed by global message number -> set of field definition numbers.
TIMESTAMP_FIELDS = {
    MESG_FILE_ID: {4},         # time_created
    MESG_SESSION: {2, 253},    # start_time, timestamp
    MESG_LAP: {2, 253},        # start_time, timestamp
    MESG_ACTIVITY: {5, 253},   # local_timestamp, timestamp
    MESG_EVENT: {253},         # timestamp
    MESG_RECORD: {253},        # timestamp
    MESG_DEVICE_INFO: {253},   # timestamp
}

# Field 253 (timestamp) appears in many message types including unknown ones,
# so we also check for field_def_num == 253 globally.


class FieldDef:
    """A field definition within a FIT definition message."""

    def __init__(self, field_def_num, size, base_type):
        self.field_def_num = field_def_num
        self.size = size
        self.base_type = base_type

    def __repr__(self):
        return f"FieldDef(num={self.field_def_num}, size={self.size}, base_type={self.base_type})"


class DefinitionMessage:
    """A parsed FIT definition message."""

    def __init__(self, local_mesg_type, endian, global_mesg_num, field_defs,
                 dev_field_defs=None, raw_bytes=None):
        self.local_mesg_type = local_mesg_type
        self.endian = endian  # 0=little, 1=big
        self.global_mesg_num = global_mesg_num
        self.field_defs = field_defs
        self.dev_field_defs = dev_field_defs or []
        self.raw_bytes = raw_bytes

    @property
    def data_size(self):
        """Total size of a data message using this definition."""
        size = sum(f.size for f in self.field_defs)
        size += sum(f.size for f in self.dev_field_defs)
        return size

    @property
    def byte_order(self):
        return '>' if self.endian == 1 else '<'

    def __repr__(self):
        return (f"DefinitionMessage(local={self.local_mesg_type}, "
                f"global={self.global_mesg_num}, fields={len(self.field_defs)})")


class DataRecord:
    """A parsed FIT data record with its raw bytes and definition reference."""

    def __init__(self, local_mesg_type, definition, raw_bytes, offset_in_file,
                 compressed_timestamp=None):
        self.local_mesg_type = local_mesg_type
        self.definition = definition
        self.raw_bytes = raw_bytes  # includes the 1-byte header
        self.offset_in_file = offset_in_file
        self.compressed_timestamp = compressed_timestamp

    @property
    def global_mesg_num(self):
        return self.definition.global_mesg_num

    def get_field_value(self, field_def_num):
        """Read a field value from the raw bytes."""
        offset = 1  # skip header byte
        for fdef in self.definition.field_defs:
            if fdef.field_def_num == field_def_num:
                return self._read_value(offset, fdef)
            offset += fdef.size
        return None

    def set_field_value(self, field_def_num, value, data=None):
        """Write a field value into the raw bytes (or a provided bytearray).

        If data is provided, writes into that bytearray at the correct
        absolute file offset. Otherwise modifies self.raw_bytes.
        """
        offset = 1  # skip header byte
        for fdef in self.definition.field_defs:
            if fdef.field_def_num == field_def_num:
                packed = self._pack_value(value, fdef)
                if data is not None:
                    abs_offset = self.offset_in_file + offset
                    data[abs_offset:abs_offset + fdef.size] = packed
                else:
                    self.raw_bytes[offset:offset + fdef.size] = packed
                return True
            offset += fdef.size
        return False

    def _read_value(self, offset, fdef):
        """Read a single value from raw_bytes at the given offset."""
        bo = self.definition.byte_order
        base = fdef.base_type & 0x1F
        raw = self.raw_bytes[offset:offset + fdef.size]
        if base in (6, 12):  # uint32, uint32z
            return struct.unpack(f'{bo}I', raw)[0]
        elif base == 5:  # sint32
            return struct.unpack(f'{bo}i', raw)[0]
        elif base in (4, 11):  # uint16, uint16z
            return struct.unpack(f'{bo}H', raw)[0]
        elif base == 3:  # sint16
            return struct.unpack(f'{bo}h', raw)[0]
        elif base in (0, 2, 10, 13):  # enum, uint8, uint8z, byte
            return raw[0]
        elif base == 1:  # sint8
            return struct.unpack('b', raw)[0]
        elif base == 8:  # float32
            return struct.unpack(f'{bo}f', raw)[0]
        elif base == 9:  # float64
            return struct.unpack(f'{bo}d', raw)[0]
        elif base in (15, 16):  # uint64, uint64z
            return struct.unpack(f'{bo}Q', raw)[0]
        elif base == 14:  # sint64
            return struct.unpack(f'{bo}q', raw)[0]
        raise ValueError(f"Unsupported base type: {base} (0x{fdef.base_type:02X})")

    def _pack_value(self, value, fdef):
        """Pack a value according to the field definition."""
        bo = self.definition.byte_order
        base = fdef.base_type & 0x1F
        if base in (6, 12):  # uint32, uint32z
            return struct.pack(f'{bo}I', int(value))
        elif base == 5:  # sint32
            return struct.pack(f'{bo}i', int(value))
        elif base in (4, 11):  # uint16, uint16z
            return struct.pack(f'{bo}H', int(value))
        elif base == 3:  # sint16
            return struct.pack(f'{bo}h', int(value))
        elif base in (0, 2, 10, 13):  # enum, uint8, uint8z, byte
            return bytes([int(value) & 0xFF])
        elif base == 1:  # sint8
            return struct.pack('b', int(value))
        elif base == 8:  # float32
            return struct.pack(f'{bo}f', value)
        elif base == 9:  # float64
            return struct.pack(f'{bo}d', value)
        elif base in (15, 16):  # uint64, uint64z
            return struct.pack(f'{bo}Q', int(value))
        elif base == 14:  # sint64
            return struct.pack(f'{bo}q', int(value))
        raise ValueError(f"Unsupported base type: {base} (0x{fdef.base_type:02X})")

    def has_field(self, field_def_num):
        """Check if this record has a field with the given definition number."""
        return any(f.field_def_num == field_def_num for f in self.definition.field_defs)

    def __repr__(self):
        return (f"DataRecord(local={self.local_mesg_type}, "
                f"global={self.global_mesg_num}, "
                f"offset={self.offset_in_file})")


class FitHeader:
    """Parsed FIT file header."""

    def __init__(self, header_size, protocol_version, profile_version,
                 data_size, data_type, header_crc, raw_bytes):
        self.header_size = header_size
        self.protocol_version = protocol_version
        self.profile_version = profile_version
        self.data_size = data_size
        self.data_type = data_type
        self.header_crc = header_crc
        self.raw_bytes = raw_bytes


class FitFile:
    """A parsed FIT file with all records preserved."""

    def __init__(self):
        self.header = None
        self.records = []           # list of DataRecord
        self.definitions = {}       # local_mesg_type -> DefinitionMessage (current)
        self.all_definitions = []   # all definition messages in order
        self.raw_definition_records = []  # (offset, raw_bytes) for each def msg

    def get_records_by_mesg(self, global_mesg_num):
        """Return all data records with the given global message number."""
        return [r for r in self.records if r.global_mesg_num == global_mesg_num]


def parse_fit_file(data):
    """Parse a FIT file from bytes/bytearray, returning a FitFile object.

    Preserves raw bytes for every record so they can be modified in-place
    or copied to construct new files.
    """
    if isinstance(data, bytes):
        data = bytearray(data)

    fit = FitFile()

    # Parse header
    header_size = data[0]
    protocol_version = data[1]
    profile_version = struct.unpack_from('<H', data, 2)[0]
    data_size = struct.unpack_from('<I', data, 4)[0]
    data_type = data[8:12]
    header_crc = 0
    if header_size >= 14:
        header_crc = struct.unpack_from('<H', data, 12)[0]

    fit.header = FitHeader(
        header_size=header_size,
        protocol_version=protocol_version,
        profile_version=profile_version,
        data_size=data_size,
        data_type=data_type,
        header_crc=header_crc,
        raw_bytes=bytearray(data[:header_size]),
    )

    # Parse data records
    offset = header_size
    end = header_size + data_size
    definitions = {}  # local_mesg_type -> DefinitionMessage
    last_timestamp = 0  # for compressed timestamp rollover

    while offset < end:
        record_header = data[offset]

        if record_header & 0x80:
            # Compressed timestamp header
            local_mesg_type = (record_header >> 5) & 0x3
            time_offset = record_header & 0x1F

            # Handle rollover
            if time_offset >= (last_timestamp & 0x1F):
                last_timestamp = (last_timestamp & 0xFFFFFFE0) + time_offset
            else:
                last_timestamp = (last_timestamp & 0xFFFFFFE0) + time_offset + 0x20

            defn = definitions.get(local_mesg_type)
            if defn is None:
                raise ValueError(
                    f"No definition for local message type {local_mesg_type} "
                    f"at offset {offset}")

            record_size = 1 + defn.data_size
            raw = bytearray(data[offset:offset + record_size])
            record = DataRecord(
                local_mesg_type=local_mesg_type,
                definition=defn,
                raw_bytes=raw,
                offset_in_file=offset,
                compressed_timestamp=last_timestamp,
            )
            fit.records.append(record)
            offset += record_size

        elif record_header & 0x40:
            # Definition message
            has_dev_fields = bool(record_header & 0x20)
            local_mesg_type = record_header & 0xF

            reserved = data[offset + 1]
            endian = data[offset + 2]
            bo = '>' if endian == 1 else '<'
            global_mesg_num = struct.unpack_from(f'{bo}H', data, offset + 3)[0]
            num_fields = data[offset + 5]

            field_defs = []
            foffset = offset + 6
            for _ in range(num_fields):
                fdn = data[foffset]
                fsz = data[foffset + 1]
                fbt = data[foffset + 2]
                field_defs.append(FieldDef(fdn, fsz, fbt))
                foffset += 3

            dev_field_defs = []
            if has_dev_fields:
                num_dev_fields = data[foffset]
                foffset += 1
                for _ in range(num_dev_fields):
                    fdn = data[foffset]
                    fsz = data[foffset + 1]
                    fbt = data[foffset + 2]
                    dev_field_defs.append(FieldDef(fdn, fsz, fbt))
                    foffset += 3

            record_size = foffset - offset
            raw = bytearray(data[offset:offset + record_size])

            defn = DefinitionMessage(
                local_mesg_type=local_mesg_type,
                endian=endian,
                global_mesg_num=global_mesg_num,
                field_defs=field_defs,
                dev_field_defs=dev_field_defs,
                raw_bytes=raw,
            )
            definitions[local_mesg_type] = defn
            fit.definitions[local_mesg_type] = defn
            fit.all_definitions.append(defn)
            fit.raw_definition_records.append((offset, raw))
            offset += record_size

        else:
            # Normal data message
            local_mesg_type = record_header & 0xF

            defn = definitions.get(local_mesg_type)
            if defn is None:
                raise ValueError(
                    f"No definition for local message type {local_mesg_type} "
                    f"at offset {offset}")

            record_size = 1 + defn.data_size
            raw = bytearray(data[offset:offset + record_size])
            record = DataRecord(
                local_mesg_type=local_mesg_type,
                definition=defn,
                raw_bytes=raw,
                offset_in_file=offset,
            )

            # Update last_timestamp if this record has a timestamp field
            if record.has_field(FIELD_TIMESTAMP):
                ts = record.get_field_value(FIELD_TIMESTAMP)
                if ts is not None and ts != 0xFFFFFFFF:
                    last_timestamp = ts

            fit.records.append(record)
            offset += record_size

    return fit


def find_timestamp_offsets(fit, data):
    """Find all byte offsets in data that contain FIT timestamp values.

    Returns a list of (offset, size, current_value) tuples for timestamp
    fields that should be shifted.
    """
    offsets = []

    for record in fit.records:
        field_offset = record.offset_in_file + 1  # skip header byte
        for fdef in record.definition.field_defs:
            is_ts = False
            # Field 253 is always a timestamp regardless of message type
            if fdef.field_def_num == FIELD_TIMESTAMP:
                is_ts = True
            # Check known timestamp fields for specific message types
            elif record.global_mesg_num in TIMESTAMP_FIELDS:
                if fdef.field_def_num in TIMESTAMP_FIELDS[record.global_mesg_num]:
                    is_ts = True

            if is_ts and fdef.size == 4:
                bo = record.definition.byte_order
                val = struct.unpack_from(f'{bo}I', data, field_offset)[0]
                # Only include valid timestamps (not invalid/0xFFFFFFFF)
                if val != 0xFFFFFFFF and val > 0:
                    offsets.append((field_offset, fdef.size, val, bo))

            field_offset += fdef.size

    return offsets


# --- FIT Encoder ---

class FitEncoder:
    """Encodes FIT activity files from structured data."""

    def __init__(self, protocol_version=0x20, profile_version=2195):
        self.protocol_version = protocol_version
        self.profile_version = profile_version
        self._data = bytearray()
        self._local_mesg_map = {}  # global_mesg_num -> local_mesg_type
        self._next_local = 0

    def _get_local_mesg_type(self, global_mesg_num):
        """Get or assign a local message type for a global message number."""
        if global_mesg_num not in self._local_mesg_map:
            self._local_mesg_map[global_mesg_num] = self._next_local
            self._next_local += 1
        return self._local_mesg_map[global_mesg_num]

    def write_definition(self, global_mesg_num, field_defs, endian=0):
        """Write a definition message.

        field_defs: list of (field_def_num, size, base_type) tuples
        """
        local = self._get_local_mesg_type(global_mesg_num)
        header = 0x40 | (local & 0xF)
        self._data.append(header)
        self._data.append(0)  # reserved
        self._data.append(endian)
        bo = '>' if endian == 1 else '<'
        self._data.extend(struct.pack(f'{bo}H', global_mesg_num))
        self._data.append(len(field_defs))
        for fdn, fsz, fbt in field_defs:
            self._data.append(fdn)
            self._data.append(fsz)
            self._data.append(fbt)

    def write_data_message(self, global_mesg_num, field_values, endian=0):
        """Write a data message.

        field_values: list of bytes objects, one per field (in definition order)
        """
        local = self._local_mesg_map[global_mesg_num]
        header = local & 0xF
        self._data.append(header)
        for fv in field_values:
            self._data.extend(fv)

    def write_raw_definition(self, raw_bytes):
        """Write a raw definition message (already encoded)."""
        # Extract local mesg type from header and global mesg num
        header = raw_bytes[0]
        local = header & 0xF
        endian = raw_bytes[2]
        bo = '>' if endian == 1 else '<'
        global_mesg_num = struct.unpack_from(f'{bo}H', raw_bytes, 3)[0]
        self._local_mesg_map[global_mesg_num] = local
        if local >= self._next_local:
            self._next_local = local + 1
        self._data.extend(raw_bytes)

    def write_raw_data(self, raw_bytes):
        """Write raw data message bytes (already encoded)."""
        self._data.extend(raw_bytes)

    def build(self):
        """Build the complete FIT file bytes."""
        data_size = len(self._data)

        # Build header (14 bytes)
        header = bytearray(14)
        header[0] = 14  # header size
        header[1] = self.protocol_version
        struct.pack_into('<H', header, 2, self.profile_version)
        struct.pack_into('<I', header, 4, data_size)
        header[8:12] = b'.FIT'
        header_crc = crc16(header[:12])
        struct.pack_into('<H', header, 12, header_crc)

        # Build complete file
        file_data = header + self._data

        # Calculate and append file CRC
        file_crc = crc16(file_data)
        file_data.extend(struct.pack('<H', file_crc))

        return bytes(file_data)


def pack_uint32(value, endian='<'):
    return struct.pack(f'{endian}I', int(value))


def pack_sint32(value, endian='<'):
    return struct.pack(f'{endian}i', int(value))


def pack_uint16(value, endian='<'):
    return struct.pack(f'{endian}H', int(value))


def pack_sint16(value, endian='<'):
    return struct.pack(f'{endian}h', int(value))


def pack_uint8(value):
    return bytes([int(value) & 0xFF])


def pack_sint8(value):
    return struct.pack('b', int(value))


def pack_enum(value):
    return bytes([int(value) & 0xFF])


def pack_string(value, size):
    encoded = value.encode('utf-8')[:size - 1]
    return encoded + b'\x00' * (size - len(encoded))


def pack_float32(value, endian='<'):
    return struct.pack(f'{endian}f', value)


def pack_uint32z(value, endian='<'):
    return struct.pack(f'{endian}I', int(value))


# Base type constants for field definitions
BT_ENUM = 0x00
BT_SINT8 = 0x01
BT_UINT8 = 0x02
BT_SINT16 = 0x83
BT_UINT16 = 0x84
BT_SINT32 = 0x85
BT_UINT32 = 0x86
BT_STRING = 0x07
BT_FLOAT32 = 0x88
BT_FLOAT64 = 0x89
BT_UINT8Z = 0x0A
BT_UINT16Z = 0x8B
BT_UINT32Z = 0x8C
BT_BYTE = 0x0D


def encode_activity_file(file_id_fields, device_info_list, events,
                         records, lap_fields, session_fields,
                         activity_fields, jump_messages=None):
    """Encode a complete FIT activity file.

    Parameters:
        file_id_fields: dict with keys: manufacturer, product, serial_number,
                        time_created (FIT timestamp)
        device_info_list: list of raw definition+data byte pairs from original,
                         or empty list
        events: list of dicts with: timestamp, event, event_type, [data]
        records: list of dicts with: timestamp, position_lat, position_long,
                 altitude, speed, heart_rate, temperature, distance, etc.
        lap_fields: dict with lap summary fields
        session_fields: dict with session summary fields
        activity_fields: dict with activity fields
        jump_messages: optional list of jump dicts with: timestamp,
                      position_lat, position_long, distance, enhanced_speed,
                      speed, hang_time, height, score

    Returns: bytes of complete FIT file
    """
    enc = FitEncoder()

    # 1. File ID message
    file_id_def = [
        (0, 1, BT_ENUM),       # type
        (1, 2, BT_UINT16),     # manufacturer
        (2, 2, BT_UINT16),     # product
        (3, 4, BT_UINT32Z),    # serial_number
        (4, 4, BT_UINT32),     # time_created
    ]
    enc.write_definition(MESG_FILE_ID, file_id_def)
    enc.write_data_message(MESG_FILE_ID, [
        pack_enum(4),  # type = activity
        pack_uint16(file_id_fields.get('manufacturer', 1)),
        pack_uint16(file_id_fields.get('product', 0)),
        pack_uint32z(file_id_fields.get('serial_number', 0)),
        pack_uint32(file_id_fields.get('time_created', 0)),
    ])

    # 2. Device info messages (copy raw if available)
    for raw_def, raw_data in device_info_list:
        enc.write_raw_definition(raw_def)
        enc.write_raw_data(raw_data)

    # 3. Event message definition
    event_def = [
        (253, 4, BT_UINT32),   # timestamp
        (0, 1, BT_ENUM),       # event
        (1, 1, BT_ENUM),       # event_type
        (3, 4, BT_UINT32),     # data
    ]
    enc.write_definition(MESG_EVENT, event_def)

    # Timer start event
    if events:
        start_evt = events[0]
        enc.write_data_message(MESG_EVENT, [
            pack_uint32(start_evt['timestamp']),
            pack_enum(start_evt.get('event', 0)),       # timer
            pack_enum(start_evt.get('event_type', 0)),   # start
            pack_uint32(start_evt.get('data', 0)),
        ])

    # 4. Record messages
    record_def = [
        (253, 4, BT_UINT32),   # timestamp
        (0, 4, BT_SINT32),     # position_lat
        (1, 4, BT_SINT32),     # position_long
        (5, 4, BT_UINT32),     # distance (scaled: value * 100)
        (73, 4, BT_UINT32),    # enhanced_speed (scaled: value * 1000)
        (78, 4, BT_UINT32),    # enhanced_altitude (scaled: (value + 500) * 5)
        (3, 1, BT_UINT8),      # heart_rate
        (13, 1, BT_SINT8),     # temperature
        (114, 4, BT_FLOAT32),  # grit
        (115, 4, BT_FLOAT32),  # flow
        (108, 2, BT_UINT16),   # enhanced_respiration_rate (scale: 100)
        (61, 2, BT_UINT16),    # unknown field 61
        (66, 2, BT_UINT16),    # unknown field 66
    ]
    enc.write_definition(MESG_RECORD, record_def)

    for rec in records:
        # Handle invalid/missing values
        lat = rec.get('position_lat', 0x7FFFFFFF)
        lon = rec.get('position_long', 0x7FFFFFFF)
        dist = rec.get('distance', 0xFFFFFFFF)
        espeed = rec.get('enhanced_speed', 0xFFFFFFFF)
        ealt = rec.get('enhanced_altitude', 0xFFFFFFFF)
        hr = rec.get('heart_rate', 0xFF)
        temp = rec.get('temperature', 0x7F)
        grit = rec.get('grit', float('nan'))
        flow = rec.get('flow', float('nan'))
        resp = rec.get('enhanced_respiration_rate', 0xFFFF)
        f61 = rec.get('field_61', 0xFFFF)
        f66 = rec.get('field_66', 0xFFFF)

        enc.write_data_message(MESG_RECORD, [
            pack_uint32(rec['timestamp']),
            pack_sint32(lat),
            pack_sint32(lon),
            pack_uint32(dist),
            pack_uint32(espeed),
            pack_uint32(ealt),
            pack_uint8(hr),
            pack_sint8(temp),
            pack_float32(grit),
            pack_float32(flow),
            pack_uint16(resp),
            pack_uint16(f61),
            pack_uint16(f66),
        ])

    # 4b. Jump messages (between records and stop event)
    if jump_messages:
        jump_def = [
            (253, 4, BT_UINT32),    # timestamp
            (5, 4, BT_SINT32),      # position_lat
            (6, 4, BT_SINT32),      # position_long
            (0, 4, BT_FLOAT32),     # distance
            (8, 4, BT_UINT32),      # enhanced_speed (scale: 1000)
            (7, 2, BT_UINT16),      # speed (scale: 1000)
            (3, 4, BT_FLOAT32),     # hang_time
            (1, 4, BT_FLOAT32),     # height
            (4, 4, BT_FLOAT32),     # score
        ]
        enc.write_definition(MESG_JUMP, jump_def)
        for jmp in jump_messages:
            enc.write_data_message(MESG_JUMP, [
                pack_uint32(jmp['timestamp']),
                pack_sint32(jmp.get('position_lat', 0x7FFFFFFF)),
                pack_sint32(jmp.get('position_long', 0x7FFFFFFF)),
                pack_float32(jmp.get('distance', float('nan'))),
                pack_uint32(jmp.get('enhanced_speed', 0xFFFFFFFF)),
                pack_uint16(jmp.get('speed', 0xFFFF)),
                pack_float32(jmp.get('hang_time', float('nan'))),
                pack_float32(jmp.get('height', float('nan'))),
                pack_float32(jmp.get('score', float('nan'))),
            ])

    # Timer stop event
    if len(events) > 1:
        stop_evt = events[-1]
        enc.write_data_message(MESG_EVENT, [
            pack_uint32(stop_evt['timestamp']),
            pack_enum(stop_evt.get('event', 0)),       # timer
            pack_enum(stop_evt.get('event_type', 4)),   # stop_all
            pack_uint32(stop_evt.get('data', 0)),
        ])

    # 5. Lap message
    # NOTE: LAP field numbers differ from SESSION. These are verified against
    # the Garmin FIT SDK profile for message type 19 (LAP).
    lap_def = [
        (253, 4, BT_UINT32),   # timestamp
        (2, 4, BT_UINT32),     # start_time
        (0, 1, BT_ENUM),       # event (lap)
        (1, 1, BT_ENUM),       # event_type (stop)
        (7, 4, BT_UINT32),     # total_elapsed_time (s * 1000)
        (8, 4, BT_UINT32),     # total_timer_time (s * 1000)
        (9, 4, BT_UINT32),     # total_distance (m * 100)
        (3, 4, BT_SINT32),     # start_position_lat
        (4, 4, BT_SINT32),     # start_position_long
        (5, 4, BT_SINT32),     # end_position_lat
        (6, 4, BT_SINT32),     # end_position_long
        (21, 2, BT_UINT16),    # total_ascent
        (22, 2, BT_UINT16),    # total_descent
        (13, 2, BT_UINT16),    # avg_speed (m/s * 1000) — LAP field 13
        (14, 2, BT_UINT16),    # max_speed (m/s * 1000) — LAP field 14
        (15, 1, BT_UINT8),     # avg_heart_rate — LAP field 15
        (16, 1, BT_UINT8),     # max_heart_rate — LAP field 16
        (254, 2, BT_UINT16),   # message_index
        (25, 1, BT_ENUM),      # sport
        (39, 1, BT_ENUM),      # sub_sport — LAP field 39
        (11, 2, BT_UINT16),    # total_calories
        (50, 1, BT_SINT8),     # avg_temperature
        (51, 1, BT_SINT8),     # max_temperature
        (124, 1, BT_SINT8),    # min_temperature — LAP field 124
        (149, 4, BT_FLOAT32),  # total_grit — LAP field 149
        (154, 4, BT_FLOAT32),  # avg_flow — LAP field 154
        (151, 2, BT_UINT16),   # jump_count — LAP field 151
        (121, 2, BT_UINT16),   # avg_vam (scale: 1000, m/s) — LAP field 121
        (41, 4, BT_UINT32),    # enhanced_avg_speed (scale: 1000) — LAP field 41
        (98, 4, BT_UINT32),    # enhanced_max_speed (scale: 1000) — LAP field 98
        (136, 2, BT_UINT16),   # enhanced_avg_respiration_rate (scale: 100) — LAP field 136
        (137, 2, BT_UINT16),   # enhanced_max_respiration_rate (scale: 100) — LAP field 137
        (27, 4, BT_SINT32),    # nec_lat (lap bounding box)
        (28, 4, BT_SINT32),    # nec_long
        (29, 4, BT_SINT32),    # swc_lat
        (30, 4, BT_SINT32),    # swc_long
    ]
    enc.write_definition(MESG_LAP, lap_def)
    enc.write_data_message(MESG_LAP, [
        pack_uint32(lap_fields.get('timestamp', 0)),
        pack_uint32(lap_fields.get('start_time', 0)),
        pack_enum(lap_fields.get('event', 9)),           # lap
        pack_enum(lap_fields.get('event_type', 1)),       # stop
        pack_uint32(lap_fields.get('total_elapsed_time', 0)),
        pack_uint32(lap_fields.get('total_timer_time', 0)),
        pack_uint32(lap_fields.get('total_distance', 0)),
        pack_sint32(lap_fields.get('start_position_lat', 0x7FFFFFFF)),
        pack_sint32(lap_fields.get('start_position_long', 0x7FFFFFFF)),
        pack_sint32(lap_fields.get('end_position_lat', 0x7FFFFFFF)),
        pack_sint32(lap_fields.get('end_position_long', 0x7FFFFFFF)),
        pack_uint16(lap_fields.get('total_ascent', 0)),
        pack_uint16(lap_fields.get('total_descent', 0)),
        pack_uint16(lap_fields.get('avg_speed', 0)),
        pack_uint16(lap_fields.get('max_speed', 0)),
        pack_uint8(lap_fields.get('avg_heart_rate', 0xFF)),
        pack_uint8(lap_fields.get('max_heart_rate', 0xFF)),
        pack_uint16(lap_fields.get('message_index', 0)),
        pack_enum(lap_fields.get('sport', 2)),            # cycling
        pack_enum(lap_fields.get('sub_sport', 8)),        # mountain
        pack_uint16(lap_fields.get('total_calories', 0)),
        pack_sint8(lap_fields.get('avg_temperature', 0x7F)),
        pack_sint8(lap_fields.get('max_temperature', 0x7F)),
        pack_sint8(lap_fields.get('min_temperature', 0x7F)),
        pack_float32(lap_fields.get('total_grit', float('nan'))),
        pack_float32(lap_fields.get('avg_flow', float('nan'))),
        pack_uint16(lap_fields.get('jump_count', 0)),
        pack_uint16(lap_fields.get('avg_vam', 0)),
        pack_uint32(lap_fields.get('enhanced_avg_speed', 0)),
        pack_uint32(lap_fields.get('enhanced_max_speed', 0)),
        pack_uint16(lap_fields.get('enhanced_avg_respiration_rate', 0xFFFF)),
        pack_uint16(lap_fields.get('enhanced_max_respiration_rate', 0xFFFF)),
        pack_sint32(lap_fields.get('nec_lat', 0x7FFFFFFF)),
        pack_sint32(lap_fields.get('nec_long', 0x7FFFFFFF)),
        pack_sint32(lap_fields.get('swc_lat', 0x7FFFFFFF)),
        pack_sint32(lap_fields.get('swc_long', 0x7FFFFFFF)),
    ])

    # 6. Session message
    # NOTE: Field numbers verified against Garmin FIT SDK profile for message
    # type 18 (SESSION). In particular, sport/sub_sport use fields 5/6 (not
    # 25/26 which are first_lap_index/num_laps).
    session_def = [
        (253, 4, BT_UINT32),   # timestamp
        (2, 4, BT_UINT32),     # start_time
        (0, 1, BT_ENUM),       # event (lap)
        (1, 1, BT_ENUM),       # event_type (stop)
        (7, 4, BT_UINT32),     # total_elapsed_time
        (8, 4, BT_UINT32),     # total_timer_time
        (9, 4, BT_UINT32),     # total_distance
        (3, 4, BT_SINT32),     # start_position_lat
        (4, 4, BT_SINT32),     # start_position_long
        (29, 4, BT_SINT32),    # nec_lat
        (30, 4, BT_SINT32),    # nec_long
        (31, 4, BT_SINT32),    # swc_lat
        (32, 4, BT_SINT32),    # swc_long
        (22, 2, BT_UINT16),    # total_ascent
        (23, 2, BT_UINT16),    # total_descent
        (14, 2, BT_UINT16),    # avg_speed
        (15, 2, BT_UINT16),    # max_speed
        (16, 1, BT_UINT8),     # avg_heart_rate
        (17, 1, BT_UINT8),     # max_heart_rate
        (254, 2, BT_UINT16),   # message_index
        (11, 2, BT_UINT16),    # total_calories
        (5, 1, BT_ENUM),       # sport — SESSION field 5
        (6, 1, BT_ENUM),       # sub_sport — SESSION field 6
        (25, 2, BT_UINT16),    # first_lap_index — SESSION field 25
        (26, 2, BT_UINT16),    # num_laps — SESSION field 26
        (28, 1, BT_ENUM),      # trigger — SESSION field 28
        (38, 4, BT_SINT32),    # end_position_lat
        (39, 4, BT_SINT32),    # end_position_long
        (57, 1, BT_SINT8),     # avg_temperature — SESSION field 57
        (58, 1, BT_SINT8),     # max_temperature — SESSION field 58
        (150, 1, BT_SINT8),    # min_temperature
        (181, 4, BT_FLOAT32),  # total_grit
        (187, 4, BT_FLOAT32),  # avg_flow
        (183, 2, BT_UINT16),   # jump_count
        (139, 2, BT_UINT16),   # avg_vam (scale: 1000, m/s)
        (124, 4, BT_UINT32),   # enhanced_avg_speed (scale: 1000)
        (125, 4, BT_UINT32),   # enhanced_max_speed (scale: 1000)
        (169, 2, BT_UINT16),   # enhanced_avg_respiration_rate (scale: 100)
        (170, 2, BT_UINT16),   # enhanced_max_respiration_rate (scale: 100)
        (180, 2, BT_UINT16),   # enhanced_min_respiration_rate (scale: 100)
        (196, 2, BT_UINT16),   # metabolic_calories
        (24, 1, BT_UINT8),     # total_training_effect (scale: 10)
        (137, 1, BT_UINT8),    # total_anaerobic_training_effect (scale: 10)
        (168, 4, BT_SINT32),   # training_load_peak (scale: 65536)
        (110, 32, BT_STRING),  # sport_profile_name (32 bytes)
    ]
    enc.write_definition(MESG_SESSION, session_def)
    enc.write_data_message(MESG_SESSION, [
        pack_uint32(session_fields.get('timestamp', 0)),
        pack_uint32(session_fields.get('start_time', 0)),
        pack_enum(session_fields.get('event', 9)),         # lap
        pack_enum(session_fields.get('event_type', 1)),     # stop
        pack_uint32(session_fields.get('total_elapsed_time', 0)),
        pack_uint32(session_fields.get('total_timer_time', 0)),
        pack_uint32(session_fields.get('total_distance', 0)),
        pack_sint32(session_fields.get('start_position_lat', 0x7FFFFFFF)),
        pack_sint32(session_fields.get('start_position_long', 0x7FFFFFFF)),
        pack_sint32(session_fields.get('nec_lat', 0x7FFFFFFF)),
        pack_sint32(session_fields.get('nec_long', 0x7FFFFFFF)),
        pack_sint32(session_fields.get('swc_lat', 0x7FFFFFFF)),
        pack_sint32(session_fields.get('swc_long', 0x7FFFFFFF)),
        pack_uint16(session_fields.get('total_ascent', 0)),
        pack_uint16(session_fields.get('total_descent', 0)),
        pack_uint16(session_fields.get('avg_speed', 0)),
        pack_uint16(session_fields.get('max_speed', 0)),
        pack_uint8(session_fields.get('avg_heart_rate', 0xFF)),
        pack_uint8(session_fields.get('max_heart_rate', 0xFF)),
        pack_uint16(session_fields.get('message_index', 0)),
        pack_uint16(session_fields.get('total_calories', 0)),
        pack_enum(session_fields.get('sport', 2)),          # cycling
        pack_enum(session_fields.get('sub_sport', 8)),      # mountain
        pack_uint16(session_fields.get('first_lap_index', 0)),
        pack_uint16(session_fields.get('num_laps', 1)),
        pack_enum(session_fields.get('trigger', 0)),        # activity_end
        pack_sint32(session_fields.get('end_position_lat', 0x7FFFFFFF)),
        pack_sint32(session_fields.get('end_position_long', 0x7FFFFFFF)),
        pack_sint8(session_fields.get('avg_temperature', 0x7F)),
        pack_sint8(session_fields.get('max_temperature', 0x7F)),
        pack_sint8(session_fields.get('min_temperature', 0x7F)),
        pack_float32(session_fields.get('total_grit', float('nan'))),
        pack_float32(session_fields.get('avg_flow', float('nan'))),
        pack_uint16(session_fields.get('jump_count', 0)),
        pack_uint16(session_fields.get('avg_vam', 0)),
        pack_uint32(session_fields.get('enhanced_avg_speed', 0)),
        pack_uint32(session_fields.get('enhanced_max_speed', 0)),
        pack_uint16(session_fields.get('enhanced_avg_respiration_rate', 0xFFFF)),
        pack_uint16(session_fields.get('enhanced_max_respiration_rate', 0xFFFF)),
        pack_uint16(session_fields.get('enhanced_min_respiration_rate', 0xFFFF)),
        pack_uint16(session_fields.get('metabolic_calories', 0)),
        pack_uint8(session_fields.get('total_training_effect', 0)),
        pack_uint8(session_fields.get('total_anaerobic_training_effect', 0)),
        pack_sint32(session_fields.get('training_load_peak', 0)),
        pack_string(session_fields.get('sport_profile_name', ''), 32),
    ])

    # 7. Activity message
    activity_def = [
        (253, 4, BT_UINT32),   # timestamp
        (0, 4, BT_UINT32),     # total_timer_time (s * 1000)
        (1, 2, BT_UINT16),     # num_sessions
        (2, 1, BT_ENUM),       # type
        (3, 1, BT_ENUM),       # event (activity)
        (4, 1, BT_ENUM),       # event_type (stop)
        (5, 4, BT_UINT32),     # local_timestamp
    ]
    enc.write_definition(MESG_ACTIVITY, activity_def)
    enc.write_data_message(MESG_ACTIVITY, [
        pack_uint32(activity_fields.get('timestamp', 0)),
        pack_uint32(activity_fields.get('total_timer_time', 0)),
        pack_uint16(activity_fields.get('num_sessions', 1)),
        pack_enum(activity_fields.get('type', 0)),          # manual
        pack_enum(activity_fields.get('event', 26)),         # activity
        pack_enum(activity_fields.get('event_type', 1)),     # stop
        pack_uint32(activity_fields.get('local_timestamp', 0)),
    ])

    return enc.build()
