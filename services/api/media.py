"""Image format validation and multipart parsing (stdlib only).

Real format validation is done by checking magic bytes *and* walking the
container structure (PNG chunk CRCs + zlib image stream, JPEG marker/SOF/EOI
walk, WebP RIFF/VP8 header), never by trusting filename extensions or the
client supplied Content-Type.
"""
import base64
import re
import zlib

MAX_PIXELS = 40_000_000
PNG_SIG = b"\x89PNG\r\n\x1a\n"
JPEG_SIG = b"\xff\xd8"
RIFF_SIG = b"RIFF"
WEBP_SIG = b"WEBP"

_SOF_MARKERS = {
    0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7,
    0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF,
}
_BOUNDARY_RE = re.compile(r'boundary=(?:"([^"]+)"|([^;\s]+))', re.I)


class MediaError(ValueError):
    """Raised when an uploaded payload is not a valid supported image."""

    def __init__(self, message, code="UNSUPPORTED_MEDIA"):
        super().__init__(message)
        self.code = code


def _fail(message, code="UNSUPPORTED_MEDIA"):
    raise MediaError(message, code)


def validate_image(data):
    """Validate raw image bytes and return metadata.

    Raises MediaError for anything that is not a structurally valid PNG, JPEG
    or WebP image, or that exceeds the pixel limit.
    """
    if not isinstance(data, (bytes, bytearray)) or len(data) == 0:
        raise MediaError("empty upload")
    data = bytes(data)
    if data.startswith(PNG_SIG):
        fmt, width, height = _validate_png(data)
    elif data.startswith(JPEG_SIG):
        fmt, width, height = _validate_jpeg(data)
    elif len(data) >= 12 and data[:4] == RIFF_SIG and data[8:12] == WEBP_SIG:
        fmt, width, height = _validate_webp(data)
    else:
        raise MediaError("unsupported or unrecognized image format (only JPEG/PNG/WebP are accepted)")
    if width <= 0 or height <= 0:
        raise MediaError("invalid image dimensions")
    if width * height > MAX_PIXELS:
        raise MediaError("image dimensions %dx%d exceed the %d pixel limit" % (width, height, MAX_PIXELS))
    return {
        "format": fmt,
        "width": int(width),
        "height": int(height),
        "ext": {"png": ".png", "jpeg": ".jpg", "webp": ".webp"}[fmt],
        "content_type": {"png": "image/png", "jpeg": "image/jpeg", "webp": "image/webp"}[fmt],
    }


def _validate_png(data):
    n = len(data)
    if n < 8 + 25 + 12:
        _fail("truncated PNG")
    pos = 8
    width = height = 0
    bit_depth = color_type = interlace = 0
    saw_ihdr = saw_iend = False
    idat = []
    first = True
    while pos < n:
        if pos + 8 > n:
            _fail("truncated PNG chunk header")
        length = int.from_bytes(data[pos:pos + 4], "big")
        ctype = data[pos + 4:pos + 8]
        if length > 0x7FFFFFFF:
            _fail("invalid PNG chunk length")
        end = pos + 8 + length
        if end + 4 > n:
            _fail("truncated PNG chunk")
        chunk = data[pos + 8:end]
        crc = int.from_bytes(data[end:end + 4], "big")
        if (zlib.crc32(ctype + chunk) & 0xFFFFFFFF) != crc:
            _fail("PNG chunk CRC mismatch")
        if first:
            if ctype != b"IHDR" or length != 13:
                _fail("PNG must start with a 13 byte IHDR chunk")
            width = int.from_bytes(chunk[0:4], "big")
            height = int.from_bytes(chunk[4:8], "big")
            bit_depth = chunk[8]
            color_type = chunk[9]
            if chunk[10] != 0 or chunk[11] != 0 or chunk[12] not in (0, 1):
                _fail("invalid PNG IHDR compression/filter/interlace fields")
            valid_depths = {
                0: (1, 2, 4, 8, 16),
                2: (8, 16),
                3: (1, 2, 4, 8),
                4: (8, 16),
                6: (8, 16),
            }
            if color_type not in valid_depths or bit_depth not in valid_depths[color_type]:
                _fail("invalid PNG color type / bit depth")
            if width <= 0 or height <= 0:
                _fail("invalid PNG dimensions")
            if width * height > MAX_PIXELS:
                _fail("PNG dimensions %dx%d exceed the %d pixel limit" % (width, height, MAX_PIXELS))
            interlace = chunk[12]
            saw_ihdr = True
            first = False
        else:
            if ctype == b"IHDR":
                _fail("duplicate PNG IHDR chunk")
            if ctype == b"IDAT":
                idat.append(chunk)
            elif ctype == b"IEND":
                if length != 0:
                    _fail("invalid PNG IEND chunk")
                saw_iend = True
                tail = data[end + 4:]
                if tail.strip(b" \t\r\n") != b"":
                    _fail("unexpected trailing data after PNG IEND")
                break
        pos = end + 4
    if not saw_ihdr or not saw_iend or not idat:
        _fail("incomplete PNG (missing IHDR, IDAT or IEND)")
    channels = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}[color_type]
    bits_per_pixel = channels * bit_depth
    stride = (width * bits_per_pixel + 7) // 8
    max_decoded = (stride + 1) * height + 1024
    if interlace == 1:
        max_decoded = max_decoded * 2 + 1024
    max_decoded = min(max_decoded, 256 * 1024 * 1024)
    decompressor = zlib.decompressobj()
    total = 0
    buf = b"".join(idat)
    try:
        while not decompressor.eof:
            out = decompressor.decompress(buf, 1 << 20)
            total += len(out)
            if total > max_decoded:
                _fail("PNG image stream expands beyond the expected scanline size")
            buf = decompressor.unconsumed_tail
            if not buf and not out:
                break
    except zlib.error:
        _fail("PNG image stream cannot be decoded")
    if not decompressor.eof:
        _fail("truncated or corrupt PNG image stream")
    if total == 0:
        _fail("empty PNG image stream")
    if interlace == 0:
        expected = (stride + 1) * height
        if total != expected:
            _fail("PNG decoded scanline size mismatch")
    return "png", width, height


def _validate_jpeg(data):
    n = len(data)
    if n < 4 or data[0:2] != JPEG_SIG:
        _fail("missing JPEG SOI marker")
    pos = 2
    width = height = 0
    saw_sof = saw_sos = saw_eoi = False
    end_pos = n
    while pos < n:
        if data[pos] != 0xFF:
            _fail("invalid JPEG marker stream")
        while pos < n and data[pos] == 0xFF:
            pos += 1
        if pos >= n:
            _fail("truncated JPEG marker")
        marker = data[pos]
        pos += 1
        if marker == 0xD9:
            saw_eoi = True
            end_pos = pos
            break
        if marker == 0x00:
            _fail("invalid JPEG marker 0x00 outside entropy data")
        if marker == 0xD8 or marker == 0x01 or 0xD0 <= marker <= 0xD7:
            continue
        if pos + 2 > n:
            _fail("truncated JPEG segment header")
        seglen = int.from_bytes(data[pos:pos + 2], "big")
        if seglen < 2 or pos + seglen > n:
            _fail("invalid JPEG segment length")
        seg_data = data[pos + 2:pos + seglen]
        if marker in _SOF_MARKERS:
            if len(seg_data) < 6:
                _fail("invalid JPEG SOF segment")
            precision = seg_data[0]
            height = int.from_bytes(seg_data[1:3], "big")
            width = int.from_bytes(seg_data[3:5], "big")
            ncomp = seg_data[5]
            if precision not in (8, 12):
                _fail("unsupported JPEG sample precision")
            if ncomp < 1 or len(seg_data) != 6 + 3 * ncomp:
                _fail("invalid JPEG component count")
            if width <= 0 or height <= 0:
                _fail("invalid JPEG dimensions")
            if width * height > MAX_PIXELS:
                _fail("JPEG dimensions %dx%d exceed the %d pixel limit" % (width, height, MAX_PIXELS))
            saw_sof = True
        if marker == 0xDA:
            if not saw_sof:
                _fail("JPEG SOS before SOF")
            saw_sos = True
            p = pos + seglen
            next_marker = None
            while p + 1 < n:
                idx = data.find(b"\xff", p)
                if idx == -1 or idx + 1 >= n:
                    break
                nxt = data[idx + 1]
                if nxt == 0x00 or 0xD0 <= nxt <= 0xD7:
                    p = idx + 2
                    continue
                if nxt == 0xFF:
                    p = idx + 1
                    continue
                if nxt == 0xD9:
                    saw_eoi = True
                    end_pos = idx + 2
                    p = n
                    break
                next_marker = idx
                break
            if saw_eoi:
                break
            if next_marker is None:
                _fail("JPEG entropy data has no EOI marker")
            pos = next_marker
            continue
        pos += seglen
    if not saw_sof or not saw_sos or not saw_eoi:
        _fail("incomplete JPEG (missing SOF, SOS or EOI)")
    if data[end_pos:].strip(b" \t\r\n") != b"":
        _fail("unexpected trailing data after JPEG EOI")
    return "jpeg", width, height


def _validate_webp(data):
    n = len(data)
    if n < 20 or data[:4] != RIFF_SIG or data[8:12] != WEBP_SIG:
        _fail("invalid WebP RIFF header")
    riff_len = int.from_bytes(data[4:8], "little")
    if riff_len + 8 > n:
        _fail("truncated WebP RIFF payload")
    pos = 12
    width = height = None
    saw_chunk = False
    while pos + 8 <= n:
        fourcc = data[pos:pos + 4]
        size = int.from_bytes(data[pos + 4:pos + 8], "little")
        start = pos + 8
        end = start + size
        if end > n:
            _fail("truncated WebP chunk")
        payload = data[start:end]
        saw_chunk = True
        if fourcc == b"VP8X":
            if len(payload) < 10:
                _fail("invalid WebP VP8X chunk")
            width = 1 + int.from_bytes(payload[4:7], "little")
            height = 1 + int.from_bytes(payload[7:10], "little")
        elif fourcc == b"VP8 ":
            if len(payload) < 10 or payload[3:6] != b"\x9d\x01\x2a":
                _fail("invalid WebP VP8 bitstream header")
            width = int.from_bytes(payload[6:8], "little") & 0x3FFF
            height = int.from_bytes(payload[8:10], "little") & 0x3FFF
        elif fourcc == b"VP8L":
            if len(payload) < 5 or payload[0] != 0x2F:
                _fail("invalid WebP VP8L signature")
            bits = int.from_bytes(payload[1:5], "little")
            width = (bits & 0x3FFF) + 1
            height = ((bits >> 14) & 0x3FFF) + 1
        pos = end + (size & 1)
    if not saw_chunk or width is None or height is None:
        _fail("WebP dimensions are missing")
    return "webp", width, height


def parse_multipart(body, content_type):
    """Parse a multipart/form-data body into (fields, files).

    files maps field name -> {"filename", "content_type", "data"}.
    """
    if not content_type or not content_type.lower().startswith("multipart/form-data"):
        raise MediaError("expected multipart/form-data", "BAD_REQUEST")
    match = _BOUNDARY_RE.search(content_type)
    if not match:
        raise MediaError("multipart boundary is missing", "BAD_REQUEST")
    boundary = (match.group(1) or match.group(2) or "").encode("latin-1")
    if not boundary:
        raise MediaError("multipart boundary is empty", "BAD_REQUEST")
    if len(boundary) > 200:
        raise MediaError("multipart boundary is too long", "BAD_REQUEST")
    delim = b"--" + boundary
    if delim + b"--" not in body:
        raise MediaError("malformed multipart body: closing boundary missing", "BAD_REQUEST")
    parts = body.split(delim)
    fields = {}
    files = {}
    for part in parts[1:]:
        if part.startswith(b"--"):
            break
        if part.startswith(b"\r\n"):
            part = part[2:]
        elif part.startswith(b"\n"):
            part = part[1:]
        if part.endswith(b"\r\n"):
            part = part[:-2]
        elif part.endswith(b"\n"):
            part = part[:-1]
        sep = part.find(b"\r\n\r\n")
        sep_len = 4
        if sep == -1:
            sep = part.find(b"\n\n")
            sep_len = 2
            if sep == -1:
                raise MediaError("malformed multipart part", "BAD_REQUEST")
        head = part[:sep].decode("utf-8", "replace")
        content = part[sep + sep_len:]
        headers = {}
        for line in head.splitlines():
            if ":" in line:
                key, value = line.split(":", 1)
                headers[key.strip().lower()] = value.strip()
        disp = headers.get("content-disposition", "")
        name_match = re.search(r'name="([^"]*)"', disp) or re.search(r"name=([^;]+)", disp)
        if not name_match:
            continue
        name = name_match.group(1).strip()
        filename_match = re.search(r'filename="([^"]*)"', disp)
        filename = filename_match.group(1) if filename_match else None
        if filename is not None or name == "file":
            files[name] = {
                "filename": filename or "",
                "content_type": headers.get("content-type", "application/octet-stream"),
                "data": content,
            }
        else:
            fields[name] = content.decode("utf-8", "replace")
    return fields, files


def decode_base64_image(value):
    """Decode a base64 string or data URL into raw bytes."""
    if not isinstance(value, str):
        raise MediaError("file_base64 must be a string", "VALIDATION_ERROR")
    text = value.strip()
    if not text:
        raise MediaError("file_base64 is empty", "VALIDATION_ERROR")
    if text.startswith("data:"):
        comma = text.find(",")
        if comma == -1:
            raise MediaError("invalid data URL", "VALIDATION_ERROR")
        text = text[comma + 1:]
    text = re.sub(r"\s+", "", text)
    try:
        return base64.b64decode(text, validate=True)
    except Exception:
        raise MediaError("invalid base64 image data", "VALIDATION_ERROR")
