#!/usr/bin/env python3
"""Video robot: writes videos.json for the AMM Patro app.

Reads the channel's public RSS feed (latest 15 videos), asks YouTube whether
each NEW video is a Short (https://www.youtube.com/shorts/<id> opens as a
Short only for Shorts; a normal video is redirected), and merges the result
into the existing videos.json so older videos stay in the list.
Contract: docs/data_feed.md in the app repo (schema_version 1, is_short).

Only the Python standard library is used. Exit code 1 and no file change
when the feed cannot be read or looks wrong.
"""
import json
import re
import sys
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path

CHANNEL_ID = "UCfqtKJ1vhZfD1H1vf09m1MA"
FEED = "https://www.youtube.com/feeds/videos.xml?channel_id=" + CHANNEL_ID
OUT = Path(__file__).resolve().parent.parent / "videos.json"
ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")
UA = "Mozilla/5.0 (compatible; amm-patro-robot)"
NS = {"a": "http://www.w3.org/2005/Atom", "yt": "http://www.youtube.com/xml/schemas/2015"}


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _get(url, follow=True):
    req = urllib.request.Request(
        url, headers={"User-Agent": UA, "Cookie": "CONSENT=YES+1; SOCS=CAI"}
    )
    opener = (
        urllib.request.build_opener()
        if follow
        else urllib.request.build_opener(_NoRedirect)
    )
    try:
        with opener.open(req, timeout=30) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, b""


def is_short(video_id):
    """True/False, or None when YouTube did not give a clear answer."""
    status, _ = _get("https://www.youtube.com/shorts/" + video_id, follow=False)
    if status == 200:
        return True
    if status in (301, 302, 303, 307, 308):
        return False
    return None


def read_feed():
    for wait in (0, 20, 40, 80, 120):  # YouTube sometimes answers 503
        time.sleep(wait)
        status, body = _get(FEED)
        if status == 200:
            break
    if status != 200:
        raise SystemExit("RSS feed answered %s" % status)
    root = ET.fromstring(body)
    got = []
    for e in root.findall("a:entry", NS):
        vid = e.findtext("yt:videoId", namespaces=NS)
        title = (e.findtext("a:title", namespaces=NS) or "").strip()
        when = e.findtext("a:published", namespaces=NS)
        if vid and ID_RE.match(vid) and title and when:
            got.append({"id": vid, "title": title[:300], "published_at": when})
    if not got:
        raise SystemExit("RSS feed had no videos")
    return got


def main():
    old = {}
    if OUT.exists():
        for v in json.loads(OUT.read_text(encoding="utf-8")).get("videos", []):
            old[v["id"]] = v
    merged = dict(old)
    for v in read_feed():
        prev = old.get(v["id"], {})
        flag = prev.get("is_short")
        if flag is None:  # new video, or never classified: ask YouTube
            flag = is_short(v["id"])
        item = dict(v)
        if flag is not None:
            item["is_short"] = flag
        merged[v["id"]] = item
    videos = sorted(merged.values(), key=lambda v: v["published_at"], reverse=True)
    videos = videos[:5000]
    data = {
        "schema_version": 1,
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "channel_id": CHANNEL_ID,
        "videos": videos,
    }
    OUT.write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    shorts = sum(1 for v in videos if v.get("is_short") is True)
    print("videos.json: %d videos, %d shorts" % (len(videos), shorts))


if __name__ == "__main__":
    sys.exit(main())
