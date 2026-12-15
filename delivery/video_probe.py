"""Read the header of an MP4 or QuickTime file: length, pixel size and the video codec's four-character code, and for
each sound track its codec's four-character code, channel count, sample rate and whether the track is enabled.

Only the box structure is read, with the standard library. The media data is never opened or decoded, so nothing here
can say what the video shows. A file whose header cannot be read raises ProbeError; no value is guessed."""
import struct
from pathlib import Path

MAX_HEADER = 64 * 1024 * 1024
CONTAINERS = {b"moov", b"trak", b"mdia", b"minf", b"stbl"}
# The brands and first boxes an MP4 or QuickTime file starts with.
FIRST_BOXES = {b"ftyp", b"moov", b"mdat", b"free", b"skip", b"wide", b"pnot"}


class ProbeError(ValueError):
    pass


def boxes(data, start=0, end=None):
    """(type, body start, body end) for each box in data[start:end]."""
    end = len(data) if end is None else end
    offset = start
    while offset < end:
        if offset + 8 > end:
            raise ProbeError("box header")
        size, kind = struct.unpack_from(">I4s", data, offset)
        body = offset + 8
        if size == 1:
            if body + 8 > end:
                raise ProbeError("box header")
            size = struct.unpack_from(">Q", data, body)[0]
            body += 8
        elif size == 0:
            size = end - offset
        if size < body - offset or offset + size > end:
            raise ProbeError("box size")
        yield kind, body, offset + size
        offset += size


def find(data, kind, start, end):
    return [(a, b) for name, a, b in boxes(data, start, end) if name == kind]


def one(data, kind, start, end):
    found = find(data, kind, start, end)
    if len(found) != 1:
        raise ProbeError(kind.decode("latin-1"))
    return found[0]


def movie_header(path):
    """The bytes of the moov box, found by walking the top-level boxes without reading the media data."""
    size = path.stat().st_size
    with path.open("rb") as stream:
        offset, first = 0, True
        while offset < size:
            stream.seek(offset)
            head = stream.read(16)
            if len(head) < 8:
                raise ProbeError("box header")
            length, kind = struct.unpack_from(">I4s", head)
            header = 8
            if length == 1:
                if len(head) < 16:
                    raise ProbeError("box header")
                length, header = struct.unpack_from(">Q", head, 8)[0], 16
            elif length == 0:
                length = size - offset
            if first and kind not in FIRST_BOXES:
                raise ProbeError("not an MP4 or QuickTime file")
            first = False
            if length < header or offset + length > size:
                raise ProbeError("box size")
            if kind == b"moov":
                if length > MAX_HEADER:
                    raise ProbeError("movie header too large")
                stream.seek(offset + header)
                data = stream.read(length - header)
                if len(data) != length - header:
                    raise ProbeError("movie header")
                return data
            offset += length
    raise ProbeError("no movie header")


def versioned(data, start, end, short, long):
    """Unpack a full box whose fields are 32-bit in version 0 and 64-bit in version 1."""
    if start + 4 > end:
        raise ProbeError("full box")
    version = data[start]
    layout = {0: short, 1: long}.get(version)
    if layout is None or start + 4 + struct.calcsize(layout) > end:
        raise ProbeError("full box")
    return struct.unpack_from(layout, data, start + 4)


def rotation(matrix):
    """0, 90, 180 or 270 for a plain rotation matrix, None for anything else."""
    a, b, _, c, d = matrix[0], matrix[1], matrix[2], matrix[3], matrix[4]
    one_ = 0x10000
    return {(one_, 0, 0, one_): 0, (0, one_, -one_, 0): 90, (-one_, 0, 0, -one_): 180,
            (0, -one_, one_, 0): 270}.get((a, b, c, d))


def probe(path):
    """{"seconds", "width", "height", "coded_width", "coded_height", "rotation", "codec", "video_tracks"} for the file's
    only video track, with "audio" (one entry per sound track, sound_entry plus "enabled") and "disabled_tracks".
    Width and height are as displayed: a 90 or 270 degree rotation swaps the coded size."""
    path = Path(path)
    try:
        data = movie_header(path)
    except OSError:
        raise ProbeError("unreadable file") from None
    except struct.error:
        raise ProbeError("box header") from None
    try:
        return read_movie(data)
    except (struct.error, IndexError):
        raise ProbeError("movie header") from None


def read_movie(data):
    end = len(data)
    if find(data, b"mvex", 0, end):
        raise ProbeError("fragmented movie")
    timescale, duration = versioned(data, *one(data, b"mvhd", 0, end), ">8xII", ">16xIQ")
    if not timescale or not duration or duration in (0xFFFFFFFF, 0xFFFFFFFFFFFFFFFF):
        raise ProbeError("movie length")
    videos, sounds, disabled = [], [], 0
    for track_start, track_end in find(data, b"trak", 0, end):
        media = one(data, b"mdia", track_start, track_end)
        handler_start, handler_end = one(data, b"hdlr", *media)
        header_start, header_end = one(data, b"tkhd", track_start, track_end)
        if header_end - header_start < 4:
            raise ProbeError("track header")
        # The track's flags: bit 0 is "enabled" (ISO/IEC 14496-12, tkhd).
        enabled = bool(data[header_start + 3] & 1)
        disabled += not enabled
        handler = data[handler_start + 8:handler_start + 12] if handler_end - handler_start >= 12 else b""
        if handler == b"soun":
            sounds.append({**sound_entry(data, media), "enabled": enabled})
            continue
        if handler != b"vide":
            continue
        skip = {0: 4 + 20 + 8 + 8, 1: 4 + 32 + 8 + 8}.get(data[header_start])
        if skip is None or header_start + skip + 36 > header_end:
            raise ProbeError("track header")
        matrix = struct.unpack_from(">9i", data, header_start + skip)
        description_start, description_end = one(data, b"stsd", *one(data, b"stbl", *one(data, b"minf", *media)))
        if description_start + 8 > description_end or struct.unpack_from(">I", data, description_start + 4)[0] != 1:
            raise ProbeError("sample description")
        entries = list(boxes(data, description_start + 8, description_end))
        if len(entries) != 1 or entries[0][2] - entries[0][1] < 28:
            raise ProbeError("sample description")
        codec, body, _ = entries[0]
        width, height = struct.unpack_from(">HH", data, body + 24)
        videos.append((codec, width, height, rotation(matrix)))
    if len(videos) != 1:
        raise ProbeError("video track count")
    codec, width, height, turn = videos[0]
    if not width or not height or turn is None or not all(32 <= byte < 127 for byte in codec):
        raise ProbeError("video track")
    shown = (height, width) if turn in (90, 270) else (width, height)
    return {"seconds": duration / timescale, "width": shown[0], "height": shown[1], "coded_width": width,
            "coded_height": height, "rotation": turn, "codec": codec.decode("ascii"), "video_tracks": 1,
            "audio": sounds, "disabled_tracks": disabled}


def sound_entry(data, media):
    """{"codec", "channels", "sample_rate"} of a sound track's only sample description; a value that cannot be read is
    None, never guessed. Version 0 and 1 descriptions (ISO and QuickTime) keep the channel count and a 16.16 rate in
    the same place; a QuickTime version 2 description keeps a 64-bit float rate and a 32-bit channel count further on."""
    try:
        description_start, description_end = one(data, b"stsd", *one(data, b"stbl", *one(data, b"minf", *media)))
        entries = list(boxes(data, description_start + 8, description_end))
    except ProbeError:
        return {"codec": None, "channels": None, "sample_rate": None}
    if len(entries) != 1:
        return {"codec": None, "channels": None, "sample_rate": None}
    kind, body, body_end = entries[0]
    codec = kind.decode("ascii") if all(32 <= byte < 127 for byte in kind) else None
    channels = rate = None
    if body_end - body >= 28:
        version = struct.unpack_from(">H", data, body + 8)[0]
        if version in (0, 1):
            channels = struct.unpack_from(">H", data, body + 16)[0]
            rate = struct.unpack_from(">I", data, body + 24)[0] >> 16
        elif version == 2 and body_end - body >= 44:
            value = struct.unpack_from(">d", data, body + 32)[0]
            rate = int(value) if value == int(value) else value
            channels = struct.unpack_from(">I", data, body + 40)[0]
    return {"codec": codec, "channels": channels or None, "sample_rate": rate or None}
