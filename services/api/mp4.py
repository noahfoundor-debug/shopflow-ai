"""Minimal stdlib ISO-BMFF / MP4 metadata parser for template preview videos.

Reads the real container boxes (ftyp / moov / mvhd / trak / mdia / hdlr /
mdat) and derives duration from metadata (mvhd timescale/duration), so the
backend never has to rely on hard-coded template durations or external
ffmpeg/ffprobe at runtime.
"""
import hashlib


class Mp4Error(ValueError):
    pass


def _iter_boxes(data, start, end):
    pos = start
    while pos + 8 <= end:
        size = int.from_bytes(data[pos:pos + 4], "big")
        box_type = data[pos + 4:pos + 8]
        header = 8
        if size == 1:
            if pos + 16 > end:
                raise Mp4Error("truncated 64-bit box size")
            size = int.from_bytes(data[pos + 8:pos + 16], "big")
            header = 16
        elif size == 0:
            size = end - pos
        if size < header or pos + size > end:
            raise Mp4Error("invalid box size")
        yield box_type, pos + header, pos + size
        pos += size
    if pos != end and any(data[pos:end]):
        raise Mp4Error("trailing bytes in MP4 container")


def _parse_mvhd(payload):
    if len(payload) < 20:
        raise Mp4Error("truncated mvhd box")
    version = payload[0]
    if version == 0:
        if len(payload) < 20:
            raise Mp4Error("truncated mvhd v0")
        timescale = int.from_bytes(payload[12:16], "big")
        duration = int.from_bytes(payload[16:20], "big")
    elif version == 1:
        if len(payload) < 32:
            raise Mp4Error("truncated mvhd v1")
        timescale = int.from_bytes(payload[20:24], "big")
        duration = int.from_bytes(payload[24:32], "big")
    else:
        raise Mp4Error("unsupported mvhd version")
    if timescale <= 0:
        raise Mp4Error("invalid mvhd timescale")
    if duration <= 0:
        raise Mp4Error("invalid mvhd duration")
    duration_ms = int(round(duration * 1000.0 / timescale))
    if duration_ms <= 0:
        raise Mp4Error("video duration is zero")
    return timescale, duration, duration_ms


def _trak_has_video(data, start, end):
    has_video_handler = False
    track_duration_ms = None
    for box_type, payload_start, payload_end in _iter_boxes(data, start, end):
        if box_type == b"mdia":
            for sub_type, sub_start, sub_end in _iter_boxes(data, payload_start, payload_end):
                if sub_type == b"hdlr":
                    payload = data[sub_start:sub_end]
                    if len(payload) >= 12 and payload[8:12] == b"vide":
                        has_video_handler = True
                elif sub_type == b"mdhd":
                    payload = data[sub_start:sub_end]
                    if len(payload) >= 20:
                        version = payload[0]
                        if version == 0:
                            timescale = int.from_bytes(payload[12:16], "big")
                            duration = int.from_bytes(payload[16:20], "big")
                        elif version == 1 and len(payload) >= 32:
                            timescale = int.from_bytes(payload[20:24], "big")
                            duration = int.from_bytes(payload[24:32], "big")
                        else:
                            continue
                        if timescale > 0 and duration > 0:
                            track_duration_ms = int(round(duration * 1000.0 / timescale))
    return has_video_handler, track_duration_ms


def parse_mp4(data):
    """Validate basic MP4 structure and return metadata including duration_ms."""
    if not isinstance(data, (bytes, bytearray)) or len(data) < 32:
        raise Mp4Error("empty or truncated MP4")
    data = bytes(data)
    saw_ftyp = saw_moov = saw_mdat = False
    mdat_payload = 0
    timescale = duration = duration_ms = None
    video_tracks = 0
    track_durations = []
    for box_type, start, end in _iter_boxes(data, 0, len(data)):
        if box_type == b"ftyp":
            if end - start < 8:
                raise Mp4Error("invalid ftyp box")
            saw_ftyp = True
        elif box_type == b"moov":
            saw_moov = True
            for sub_type, sub_start, sub_end in _iter_boxes(data, start, end):
                if sub_type == b"mvhd":
                    if timescale is not None:
                        raise Mp4Error("duplicate mvhd box")
                    timescale, duration, duration_ms = _parse_mvhd(data[sub_start:sub_end])
                elif sub_type == b"trak":
                    has_video, track_ms = _trak_has_video(data, sub_start, sub_end)
                    if has_video:
                        video_tracks += 1
                        if track_ms is not None:
                            track_durations.append(track_ms)
        elif box_type == b"mdat":
            saw_mdat = True
            mdat_payload += max(0, end - start)
    if not saw_ftyp:
        raise Mp4Error("missing ftyp box")
    if not saw_moov or timescale is None or duration_ms is None:
        raise Mp4Error("missing moov/mvhd metadata")
    if not saw_mdat or mdat_payload <= 0:
        raise Mp4Error("missing or empty mdat box")
    if video_tracks <= 0:
        raise Mp4Error("no video track")
    if track_durations:
        # Prefer video track duration when present; it should be close to mvhd.
        track_ms = max(track_durations)
        if track_ms > 0:
            duration_ms = track_ms
    return {
        "duration_ms": int(duration_ms),
        "timescale": int(timescale),
        "duration_units": int(duration),
        "video_tracks": int(video_tracks),
        "mdat_bytes": int(mdat_payload),
        "size": len(data),
    }


def inspect_video_file(path):
    """Read a video file once and return {sha256, duration_ms, size, ...}."""
    with open(path, "rb") as handle:
        data = handle.read()
    info = parse_mp4(data)
    info["sha256"] = hashlib.sha256(data).hexdigest()
    info["size"] = len(data)
    return info
