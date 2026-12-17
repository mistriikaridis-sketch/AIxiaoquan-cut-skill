"""Render timed cuts from one source, with pitch-preserving audio and optional subtitles."""
import argparse
import json
import math
from pathlib import Path
import shutil
import subprocess
import tempfile


def read_cuts(path, duration):
    cuts = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(cuts, list) or not cuts:
        raise ValueError("Cuts must be a nonempty list of [start, end] pairs")
    for pair in cuts:
        if not isinstance(pair, list) or len(pair) != 2:
            raise ValueError(f"Invalid cut pair: {pair}")
        start, end = pair
        if (type(start) not in (float, int) or type(end) not in (float, int)
                or not math.isfinite(start) or not math.isfinite(end)
                or not 0 <= start < end <= duration + 0.02 or end - start < 0.05):
            raise ValueError(f"Cut outside source or shorter than 0.05 s: {pair}")
    return cuts


def size_filter(size, fit):
    if not size:
        return "scale=trunc(iw/2)*2:trunc(ih/2)*2"
    width, height = (int(n) for n in size.lower().split("x"))
    if min(width, height) < 2 or width % 2 or height % 2:
        raise ValueError("Width and height must be positive even integers")
    scale = f"scale={width}:{height}:force_original_aspect_ratio="
    if fit == "crop":
        return scale + f"increase:force_divisible_by=2,crop={width}:{height}"
    return scale + f"decrease:force_divisible_by=2,pad={width}:{height}:(ow-iw)/2:(oh-ih)/2"


def media_duration(source):
    result = subprocess.check_output(
        ["ffprobe", "-v", "error", "-show_entries", "stream=codec_type:format=duration",
         "-of", "json", str(source)], encoding="utf-8",
    )
    media = json.loads(result)
    if not {"video", "audio"} <= {stream["codec_type"] for stream in media["streams"]}:
        raise ValueError("The source must have both a video stream and an audio stream")
    return float(media["format"]["duration"])


def render(args):
    if not 0.5 <= args.speed <= 2.0 or not 1 <= args.fps <= 120:
        raise ValueError("Speed must be in [0.5, 2] and FPS in [1, 120]")
    source = args.source.resolve(strict=True)
    output = args.output.resolve()
    if output.suffix.lower() != ".mp4" or output.exists():
        raise ValueError("Choose a new .mp4 output path")
    cuts = read_cuts(args.cuts, media_duration(source))
    if any(end - start < 1 / args.fps for start, end in cuts):
        raise ValueError("Each cut must cover at least one output frame before retiming")
    dimensions = size_filter(args.size, args.fit)
    command = ["ffmpeg", "-hide_banner", "-nostdin", "-v", "error", "-xerror", "-n",
               "-filter_complex_threads", "2"]
    filters = []
    pairs = []
    for index, (start, end) in enumerate(cuts):
        frames = max(1, round((end - start) * args.fps))
        seconds = frames / args.fps
        fade = min(0.012, seconds / 4)
        command += ["-ss", str(start), "-t", str(end - start), "-i", str(source)]
        filters += [
            f"[{index}:v:0]setpts=PTS-STARTPTS,fps={args.fps},"
            f"tpad=stop_mode=clone:stop_duration=0.2,trim=end_frame={frames},setsar=1[v{index}]",
            f"[{index}:a:0]asetpts=PTS-STARTPTS,aresample=48000,apad,atrim=duration={seconds:.8f},"
            f"afade=t=in:d={fade:.8f},afade=t=out:st={seconds - fade:.8f}:d={fade:.8f}[a{index}]",
        ]
        pairs.append(f"[v{index}][a{index}]")
    filters.append("".join(pairs) + f"concat=n={len(cuts)}:v=1:a=1[v][a]")
    with tempfile.TemporaryDirectory() as temporary:
        video = f"[v]settb=AVTB,setpts=PTS/{args.speed},fps={args.fps},{dimensions},setsar=1"
        if args.captions:
            ext = args.captions.suffix.lower()
            if ext not in {".ass", ".srt"}:
                raise ValueError("Captions must be .ass or .srt, timed against the rendered video")
            filename = "captions" + ext
            shutil.copyfile(args.captions, Path(temporary) / filename)
            video += f",subtitles={filename}"
        filters.append(video + "[outv]")
        filters.append(f"[a]atempo={args.speed},loudnorm=I=-16:TP=-2:LRA=9,aresample=48000[outa]")
        command += ["-filter_complex", ";".join(filters), "-map", "[outv]", "-map", "[outa]",
                    "-c:v", "libx264", "-preset", "fast", "-crf", "19", "-pix_fmt", "yuv420p",
                    "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(output)]
        subprocess.run(command, cwd=temporary, check=True)
    print(output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--cuts", type=Path, required=True, help="JSON list of source-time pairs")
    parser.add_argument("--captions", type=Path, help="ASS or SRT in final output time")
    parser.add_argument("--speed", type=float, default=1.0)
    parser.add_argument("--fps", type=int, default=30)
    parser.add_argument("--size", help="Output size as WIDTHxHEIGHT")
    parser.add_argument("--fit", choices=("pad", "crop"), default="pad")
    render(parser.parse_args())


if __name__ == "__main__":
    main()
