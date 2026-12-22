"""Stage SRS v2 with stored DEFLATE blocks for the XZ-compressed firmware."""
from pathlib import Path
import re
import sys
import zlib


def payload(data):
    if data[:4] != b"SRS\x02":
        raise ValueError("Expected SRS v2")
    stream = zlib.decompressobj()
    body = stream.decompress(data[4:])
    if not stream.eof or stream.unused_data or not body:
        raise ValueError("Expected one complete SRS zlib stream")
    return body


def stage(dest, codes):
    source = Path(__file__).resolve().parent / "rules"
    for code in codes:
        if not re.fullmatch("[A-Z]{2}", code):
            raise ValueError("Invalid region code")
        name = code + ".srs"
        original = (source / name).read_bytes()
        body = payload(original)
        target = dest / name
        with target.open("xb") as f:
            f.write(original[:4] + zlib.compress(body, level=0))
        if payload(target.read_bytes()) != body:
            raise ValueError("SRS payload changed for " + code)


if __name__ == "__main__":
    if len(sys.argv) < 3:
        sys.exit("Usage: stage.py EMPTY_DIRECTORY REGION ...")
    stage(Path(sys.argv[1]), sys.argv[2:])
