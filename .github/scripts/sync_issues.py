#!/usr/bin/env python3
"""Keep the website's issue list in step with the Beehiiv publication.

Reads the publication's public sitemap, finds issues the site doesn't have yet,
and adds them to data/issues.json with their cover. No API key needed.

- Existing entries are never rewritten. The one exception: an entry that only
  links to the publication's front page gets its own link once one is known.
- Hand-written extras (topic, idea, try, watch) go in data/issues-overrides.json,
  keyed by issue number. The pages lay them on top of this list.
- An issue is recognised by its title: "Issue 20. Where we go next."

Usage: sync_issues.py          write changes
       sync_issues.py --check  report only, change nothing
"""
import html
import json
import re
import sys
import time
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data" / "issues.json"
COVERS = ROOT / "publication" / "covers"
OVERVIEW = ROOT / "overview" / "index.html"
PUB = "https://read.clinicallyintelligent.com/"
IMAGE_HOST = "media.beehiiv.com"
MAX_IMAGE_BYTES = 5_000_000
USER_AGENT = "CI-site-sync/1.0 (+https://clinicallyintelligent.com)"


def fetch(url, tries=3):
    for attempt in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.read(MAX_IMAGE_BYTES + 1)
        except OSError:
            if attempt == tries - 1:
                raise
            time.sleep(3 * (attempt + 1))


def slug_number(url):
    """Issue number from a link such as /p/issue20 or /p/issue-08-what..., if it has one."""
    m = re.match(r"issue-?0*(\d+)(?:-|$)", urlparse(url).path.rsplit("/", 1)[-1])
    return int(m.group(1)) if m else None


def meta(page, name):
    for tag in re.findall(r"<meta\b[^>]*>", page):
        attrs = {k.lower(): a or b for k, a, b in re.findall(r"""([\w:-]+)\s*=\s*(?:"([^"]*)"|'([^']*)')""", tag)}
        if name in (attrs.get("property"), attrs.get("name")):
            return html.unescape(attrs.get("content", "")).strip()
    return ""


def parse_issue(url, page):
    """Return (entry, cover image link), or None if the page isn't a numbered issue."""
    m = re.match(r"Issue\s+0*(\d+)\s*[.:|\-\u2013\u2014]?\s*(.+)", meta(page, "og:title") or meta(page, "twitter:title"), re.S)
    if not m:
        return None
    published = re.search(r'"datePublished"\s*:\s*"(\d{4}-\d{2})', page)
    date = published.group(1) if published else meta(page, "article:published_time")[:7]
    title = m.group(2).strip()
    entry = {
        "number": int(m.group(1)),
        "title": title,
        "date": date,
        "url": url,
        "subtitle": meta(page, "og:description") or meta(page, "description"),
        "cover": "",
        "topic": short_topic(title),
    }
    return entry, meta(page, "og:image")


def short_topic(title):
    """A label that fits the spine: the title's first clause, or nothing if it's too long."""
    first = re.split(r"[,.?:(]", title)[0].strip()
    return first if len(first) <= 22 else ""


def save_cover(number, image_url, write):
    """Keep a copy of the cover so readers' browsers don't have to call Beehiiv."""
    if urlparse(image_url).scheme != "https" or urlparse(image_url).hostname != IMAGE_HOST:
        return ""
    small = re.sub(r"quality=\d+", "quality=80,format=jpeg", image_url, count=1)
    for candidate in dict.fromkeys((small, image_url)):
        try:
            data = fetch(candidate)
        except OSError:
            continue
        ext = "jpg" if data[:3] == b"\xff\xd8\xff" else "png" if data[:8] == b"\x89PNG\r\n\x1a\n" else None
        if ext and len(data) <= MAX_IMAGE_BYTES:
            path = COVERS / f"issue-{number:02d}.{ext}"
            if write:
                path.write_bytes(data)
            return f"/publication/covers/{path.name}"
    return ""


def sync(write=True):
    issues = json.loads(DATA.read_text("utf-8"))
    by_number = {i["number"]: i for i in issues}
    known = {i["url"] for i in issues}
    links = re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", fetch(PUB + "sitemap.xml").decode("utf-8"))
    links = [html.unescape(u) for u in links if u.startswith(PUB + "p/")]
    if not links:
        raise SystemExit("No issues found in the Beehiiv sitemap. Nothing changed.")

    changes, problems = [], []
    for url in links:
        if url in known:
            continue
        number = slug_number(url)
        parsed = None
        if number not in by_number:
            parsed = parse_issue(url, fetch(url).decode("utf-8", "replace"))
            if parsed is None:
                if number is not None:
                    problems.append(f"{url}: no title like 'Issue {number}. ...'")
                continue
            number = parsed[0]["number"]
        existing = by_number.get(number)
        if existing:
            if existing["url"].rstrip("/") == PUB.rstrip("/"):
                existing["url"] = url
                changes.append(f"Issue {number}: linked straight to the issue")
            continue
        entry, image = parsed
        if not re.fullmatch(r"\d{4}-\d{2}", entry["date"]):
            problems.append(f"{url}: no publish date found")
            continue
        entry["cover"] = save_cover(number, image, write)
        by_number[number] = entry
        changes.append(f"Issue {number}: added \"{entry['title']}\"" + ("" if entry["cover"] else " (no cover)"))

    if write and changes:
        ordered = [by_number[n] for n in sorted(by_number)]
        DATA.write_text(json.dumps(ordered, indent=1, ensure_ascii=False) + "\n", "utf-8")
    if write:
        update_count(len(by_number))
    return changes, problems


def update_count(count):
    page = OVERVIEW.read_text("utf-8")
    updated = re.sub(r"(<span data-issue-count>)\d+(</span>)", rf"\g<1>{count}\g<2>", page)
    if updated != page:
        OVERVIEW.write_text(updated, "utf-8")


if __name__ == "__main__":
    done, failed = sync(write="--check" not in sys.argv)
    print("\n".join(done) or "Already up to date.")
    if failed:
        print("Needs a look:\n" + "\n".join(failed), file=sys.stderr)
        sys.exit(1)
