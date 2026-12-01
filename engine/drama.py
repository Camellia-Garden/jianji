"""短剧素材目录与集数/镜头命名；扫描不会改变源文件。"""
from __future__ import annotations
from collections import defaultdict
from pathlib import Path
import re
import unicodedata

VIDEO_EXTENSIONS = {".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v", ".mts", ".m2ts", ".ts"}


def parse_filename(name: str) -> tuple[int, int] | None:
    stem = unicodedata.normalize("NFKC", Path(name).stem).strip()
    separator = r"[\s_\-—.|]"  # NFKC also converts the full-width separator ｜ to |.
    patterns = [
        rf"(?:^|第)\s*(\d+)\s*集{separator}*第?\s*(?:镜头|镜|shot|s)?\s*(\d+)(?!\d)",
        rf"^(?:ep|e)\s*(\d+)(?:{separator}*(?:shot|s|镜头)\s*|{separator}+)(\d+)(?!\d)",
        rf"^(\d+){separator}+(?:镜头|shot|s)?\s*(\d+)(?!\d)",
    ]
    matches = [match for pattern in patterns if (match := re.search(pattern, stem, re.IGNORECASE))]
    if matches:
        # Use the leading identifier, even when the description mentions another episode.
        match = min(matches, key=lambda m: m.start())
        episode, shot = map(int, match.groups())
        if episode > 0 and shot >= 0:
            return episode, shot
    return None


def fingerprint(path: str | Path) -> dict:
    p = Path(path).resolve(strict=True)
    stat = p.stat()
    return {"path": str(p), "size": stat.st_size, "mtime_ns": stat.st_mtime_ns}


def scan_directory(directory: str, recursive: bool = False) -> dict:
    root = Path(directory).expanduser().resolve(strict=True)
    if not root.is_dir():
        raise ValueError("请选择素材文件夹")
    groups = defaultdict(list)
    unmatched, skipped = [], []
    for path in (root.rglob("*") if recursive else root.iterdir()):
        if not path.is_file() or path.suffix.lower() not in VIDEO_EXTENSIONS:
            continue
        real = path.resolve()
        if not real.is_relative_to(root):
            skipped.append({"name": path.name, "reason": "链接指向目录外"})
            continue
        parsed = parse_filename(path.name)
        if parsed is None:
            unmatched.append(str(path.relative_to(root)))
            continue
        episode, shot = parsed
        groups[episode].append({"shot": shot, "name": str(path.relative_to(root)), **fingerprint(real)})
    episodes = []
    for number, clips in sorted(groups.items()):
        clips.sort(key=lambda c: (c["shot"], c["name"].casefold()))
        counts = defaultdict(list)
        for clip in clips:
            counts[clip["shot"]].append(clip["name"])
        conflicts = [{"shot": n, "files": files} for n, files in counts.items() if len(files) > 1]
        episodes.append({"episode": number, "clips": clips, "count": len(clips),
                         "conflicts": conflicts, "ready": not conflicts})
    return {"directory": str(root), "recursive": recursive, "episodes": episodes,
            "unmatched": sorted(unmatched), "skipped": skipped,
            "total_clips": sum(e["count"] for e in episodes)}
