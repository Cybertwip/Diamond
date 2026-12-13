#!/usr/bin/env python3
"""Prepare a screen-resolution MP4 alongside a high-resolution original."""
import argparse
import json
import os
from pathlib import Path
import struct
import subprocess
import tempfile


def source_tag(source):
    with source.open("rb") as movie:
        size = os.fstat(movie.fileno()).st_size
        n = min(size, 4096)
        last = size - n
        digest = 0xcbf29ce484222325
        for offset in (0, last // 2, last):
            movie.seek(offset)
            sample = movie.read(n)
            if len(sample) != n:
                raise OSError("Source changed while reading")
            for value in sample:
                digest = ((digest ^ value) * 0x100000001b3) & 0xffffffffffffffff
    return struct.pack(">I4s16s", 40, b"free", b"Diamond media v1") + struct.pack("<QQ", size, digest)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("--directory", type=Path, help="Directory containing the original on the device")
    args = parser.parse_args()
    source = args.source
    if source.suffix.lower() != ".mp4":
        parser.error("Select an MP4 file")
    output = (args.directory or source.parent) / (source.stem + "-j36.mp4")
    tag = source_tag(source)
    if output.exists():
        with output.open("rb") as previous:
            if previous.seek(0, os.SEEK_END) >= len(tag):
                previous.seek(-len(tag), os.SEEK_END)
                if previous.read() == tag:
                    print(output)
                    return
        parser.error(f"The destination already contains another file: {output}")
    streams = json.loads(subprocess.check_output([
        "ffprobe", "-v", "error", "-show_entries", "stream=codec_type,codec_name,sample_rate",
        "-of", "json", source]))["streams"]
    audio = next((s for s in streams if s["codec_type"] == "audio"), None)
    audio_args = ["-c:a", "copy"] if audio and audio.get("codec_name") == "aac" else [
        "-c:a", "aac", "-ac", "2", "-ar", "48000", "-b:a", "160k"]
    with tempfile.TemporaryDirectory(dir=output.parent, prefix=".diamond-media-") as tmp:
        encoded = Path(tmp) / "movie.mp4"
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-i", source, "-map", "0:v:0",
                        "-map", "0:a:0?", "-vf", "scale=640:480:force_original_aspect_ratio=decrease:force_divisible_by=2,setsar=1",
                        "-fpsmax", "30", "-c:v", "mpeg4", "-q:v", "4", "-pix_fmt", "yuv420p",
                        *audio_args, "-movflags", "+faststart", encoded], check=True)
        if tag != source_tag(source):
            raise OSError("Source changed during conversion")
        with encoded.open("ab") as movie:
            movie.write(tag)
            movie.flush()
            os.fsync(movie.fileno())
        os.replace(encoded, output)
    print(output)


if __name__ == "__main__":
    main()
