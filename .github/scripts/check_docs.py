"""Validate local inline Markdown links and heading anchors in tracked documentation."""

from collections import Counter
from pathlib import Path
import re
import subprocess
from urllib.parse import unquote, urlsplit


FENCE = re.compile(r"^\s*(`{3,}|~{3,})(.*)$")
HEADING = re.compile(r"^\s{0,3}#{1,6}\s+(.+?)\s*#*\s*$")
LINK = re.compile(r"\[[^\]\n]+\]\(\s*(?:<([^>\n]+)>|([^\s)]+))")
INLINE_CODE = re.compile(r"(`+).*?\1")


def prose_lines(text):
    active_fence = ""
    for number, line in enumerate(text.splitlines(), start=1):
        fence = FENCE.match(line)
        if fence:
            marker, remainder = fence.groups()
            if not active_fence:
                active_fence = marker
            elif marker[0] == active_fence[0] and len(marker) >= len(active_fence) and not remainder.strip():
                active_fence = ""
        elif not active_fence:
            yield number, line


def anchors(text):
    seen = Counter()
    result = set()
    for _, line in prose_lines(text):
        heading = HEADING.match(line)
        if heading:
            slug = "".join(
                char for char in heading[1].strip().lower().replace(" ", "-")
                if char.isalnum() or char in "-_"
            )
            candidate = slug
            while candidate in result:
                seen[slug] += 1
                candidate = f"{slug}-{seen[slug]}"
            result.add(candidate)
    return result


def main():
    root = Path(__file__).resolve().parents[2]
    tracked = subprocess.check_output(["git", "ls-files", "-z", "--", "*.md"], cwd=root)
    documents = [root / path for path in tracked.decode("utf-8").split("\0") if path]
    errors = []
    checked = 0
    for document in documents:
        for line_number, line in prose_lines(document.read_text(encoding="utf-8")):
            for match in LINK.finditer(INLINE_CODE.sub("", line)):
                location = next(item for item in match.groups() if item is not None)
                url = urlsplit(location)
                if url.scheme or url.netloc:
                    continue
                checked += 1
                raw_target = unquote(url.path)
                if raw_target.startswith("/"):
                    target = (root / raw_target.lstrip("/")).resolve()
                elif raw_target:
                    target = (document.parent / raw_target).resolve()
                else:
                    target = document
                prefix = f"{document.relative_to(root)}:{line_number}"
                if not target.is_relative_to(root) or not target.exists():
                    errors.append(f"{prefix}: invalid local link {location!r}")
                elif url.fragment and target.is_file() and target.suffix.lower() == ".md":
                    if unquote(url.fragment) not in anchors(target.read_text(encoding="utf-8")):
                        errors.append(f"{prefix}: invalid Markdown heading anchor {location!r}")
    if errors:
        raise SystemExit("\n".join(errors))
    print(f"Validated {checked} local links in {len(documents)} tracked Markdown files.")


if __name__ == "__main__":
    main()
