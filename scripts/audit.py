"""Inspect delivered videos and compare file hashes, audio and subtitles."""
import argparse
from collections import defaultdict
import hashlib
from itertools import combinations
import json
from pathlib import Path
import re
import subprocess


def path_from(manifest, value):
    return (manifest.parent / value).resolve() if value else None


def fingerprint(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def stream_info(path):
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries",
         "stream=codec_type,codec_name,width,height,r_frame_rate:format=duration",
         "-of", "json", str(path)],
        capture_output=True, check=True, text=True, encoding="utf-8",
    )
    return json.loads(result.stdout)


def decode_video(path):
    result = subprocess.run(
        ["ffmpeg", "-v", "error", "-nostdin", "-xerror", "-i", str(path),
         "-map", "0:v:0", "-an", "-f", "null", "-"],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    return {"passed": result.returncode == 0, "error": result.stderr.strip() or None}


def silence(log, detector):
    starts = []
    intervals = []
    event = re.compile(r"\b(silence_start|silence_end):\s*(-?\d+(?:\.\d+)?)")
    for line in log.splitlines():
        if f"silencedetect@{detector} " not in line:
            continue
        match = event.search(line)
        if not match:
            continue
        time = float(match[2])
        if match[1] == "silence_start":
            starts.append(time)
        elif starts:
            start = starts.pop(0)
            intervals.append({"start": round(start, 3), "end": round(time, 3),
                              "seconds": round(time - start, 3)})
    return intervals


def audio_metrics(path):
    filters = ("ebur128=peak=true,"
               "silencedetect@low=n=-45dB:d=0.45,"
               "silencedetect@gap=n=-85dB:d=0.2")
    result = subprocess.run(
        ["ffmpeg", "-hide_banner", "-v", "info", "-nostdin", "-xerror", "-i",
         str(path), "-map", "0:a:0", "-vn", "-af", filters, "-f", "null", "-"],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    if result.returncode:
        return {"passed": False, "error": "\n".join(result.stderr.splitlines()[-8:])}
    summary = result.stderr.rsplit("Summary:", 1)[-1]
    metrics = {"passed": True}
    for key, label, unit in (
        ("integrated_lufs", "I", "LUFS"), ("range_lu", "LRA", "LU"),
        ("true_peak_dbtp", "Peak", "dBFS")
    ):
        match = re.search(rf"\b{label}:\s*(-?\d+(?:\.\d+)?)\s+{unit}\b", summary)
        metrics[key] = float(match[1]) if match else None
    metrics["low_level_intervals"] = silence(result.stderr, "low")
    metrics["near_silent_intervals"] = silence(result.stderr, "gap")
    return metrics


def subtitle_grams(path):
    if not path or not path.is_file():
        return set()
    body = "".join(line for line in path.read_text(encoding="utf-8-sig").splitlines()
                   if "-->" not in line and not line.strip().isdigit())
    normalized = "".join(char for char in body.casefold() if char.isalnum())
    return {normalized[i:i + 8] for i in range(len(normalized) - 7)}


def source_index(directory):
    if not directory:
        return {}
    names = defaultdict(list)
    for path in Path(directory).rglob("*"):
        if path.is_file():
            names[path.name].append(path.resolve())
    return names


def inspect(manifests, include_source, source_dir=None):
    videos = []
    unpaired = []
    errors = []
    distinct_paths = set()
    source_cache = {}
    moved_sources = source_index(source_dir)
    groups = {"video": defaultdict(list), "source": defaultdict(list)}
    subtitles = []
    for manifest in map(Path, manifests):
        records = json.loads(manifest.read_text(encoding="utf-8-sig"))
        for entry in records:
            title = entry["title"]
            video = path_from(manifest, entry.get("video_path"))
            if video is None:
                unpaired.append(title)
                continue
            if video in distinct_paths:
                errors.append({"title": title, "video": str(video), "issue": "repeated_manifest_path"})
                continue
            distinct_paths.add(video)
            row = {"title": title, "video": str(video)}
            videos.append(row)
            if not video.is_file():
                row["issue"] = "missing_file"
                continue
            digest = fingerprint(video)
            row["sha256"] = digest
            if entry.get("video_sha256"):
                row["hash_matches_manifest"] = digest == entry["video_sha256"].lower()
            groups["video"][digest].append(str(video))
            try:
                row["media"] = stream_info(video)
            except subprocess.CalledProcessError as exc:
                row["probe_error"] = exc.stderr.strip()
            row["video_decode"] = decode_video(video)
            row["audio"] = audio_metrics(video)
            subtitles.append((str(video), subtitle_grams(path_from(manifest, entry.get("subtitle_path")))))
            if include_source:
                source = path_from(manifest, entry.get("source_video"))
                from_index = False
                matches = moved_sources.get(source.name, []) if source else []
                if source and not source.is_file() and len(matches) == 1:
                    source = matches[0]
                    from_index = True
                if source and source.is_file():
                    if source not in source_cache:
                        source_cache[source] = {"path": str(source), "sha256": fingerprint(source),
                                                "audio": audio_metrics(source)}
                    data = source_cache[source]
                    if entry.get("source_sha256") and data["sha256"] != entry["source_sha256"].lower():
                        row["source"] = {"path": str(source), "issue": "source_hash_mismatch"}
                    else:
                        row["source"] = dict(data, found_by_filename=from_index)
                        groups["source"][data["sha256"]].append(str(video))
                else:
                    row["source"] = {"path": str(source) if source else None, "issue": "source_unavailable"}
    overlaps = []
    for (left, a), (right, b) in combinations(subtitles, 2):
        if a and b:
            shared = len(a & b)
            ratio = shared / min(len(a), len(b))
            if shared >= 10 and ratio >= 0.25:
                overlaps.append({"video_a": left, "video_b": right, "shared_8gram_ratio": round(ratio, 3)})
    return {
        "existing_video_count": sum("sha256" in row for row in videos),
        "videos": videos, "unpaired": unpaired, "manifest_issues": errors,
        "identical_video_files": [paths for paths in groups["video"].values() if len(paths) > 1],
        "shared_source_bytes": [paths for paths in groups["source"].values() if len(paths) > 1],
        "subtitle_review_candidates": overlaps,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifests", nargs="+", help="One or more asset-pairs.json files")
    parser.add_argument("--include-source", action="store_true", help="Analyze referenced originals")
    parser.add_argument("--source-dir", type=Path, help="Find moved originals by unique filename")
    args = parser.parse_args()
    if args.source_dir and (not args.include_source or not args.source_dir.is_dir()):
        parser.error("--source-dir requires --include-source and an existing directory")
    print(json.dumps(inspect(args.manifests, args.include_source, args.source_dir),
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
