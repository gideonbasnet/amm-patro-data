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


def _page(url):
    status, body = _get(url)
    return body.decode("utf-8", "replace") if status == 200 else ""


def _initial_data(html):
    m = re.search(r"ytInitialData\s*=\s*", html)
    if not m:
        return None
    try:
        return json.JSONDecoder().raw_decode(html[m.end():])[0]
    except ValueError:
        return None


def _walk(o, found, tokens):
    """Collects (id, title) of videos and the 'load more' tokens."""
    if isinstance(o, dict):
        if "shortsLockupViewModel" in o:
            v = o["shortsLockupViewModel"]
            try:
                vid = v["onTap"]["innertubeCommand"]["reelWatchEndpoint"]["videoId"]
                title = v["overlayMetadata"]["primaryText"]["content"]
                found.append((vid, title))
            except (KeyError, TypeError):
                pass
        elif (
            "lockupViewModel" in o
            and isinstance(o["lockupViewModel"], dict)
            and o["lockupViewModel"].get("contentType") == "LOCKUP_CONTENT_TYPE_VIDEO"
        ):
            v = o["lockupViewModel"]
            try:
                found.append(
                    (v["contentId"], v["metadata"]["lockupMetadataViewModel"]["title"]["content"])
                )
            except (KeyError, TypeError):
                pass
        elif "videoRenderer" in o:
            v = o["videoRenderer"]
            try:
                title = "".join(r["text"] for r in v["title"]["runs"])
                found.append((v["videoId"], title))
            except (KeyError, TypeError):
                pass
        if "continuationCommand" in o and isinstance(o["continuationCommand"], dict):
            tok = o["continuationCommand"].get("token")
            if tok:
                tokens.append(tok)
        for x in o.values():
            _walk(x, found, tokens)
    elif isinstance(o, list):
        for x in o:
            _walk(x, found, tokens)


def read_tab(tab):
    """All videos of the channel's 'shorts' or 'videos' tab: [(id, title)]."""
    html = _page("https://www.youtube.com/channel/%s/%s" % (CHANNEL_ID, tab))
    data = _initial_data(html)
    if data is None:
        return None
    found, tokens = [], []
    _walk(data, found, tokens)
    key = re.search(r'"INNERTUBE_API_KEY":"([^"]+)"', html)
    ver = re.search(r'"INNERTUBE_CONTEXT_CLIENT_VERSION":"([^"]+)"', html)
    seen_tokens = set()
    pages = 0
    while tokens and key and ver and pages < 60:
        tok = tokens.pop(0)
        if tok in seen_tokens:
            continue
        seen_tokens.add(tok)
        pages += 1
        body = json.dumps(
            {
                "context": {"client": {"clientName": "WEB", "clientVersion": ver.group(1), "hl": "ne"}},
                "continuation": tok,
            }
        ).encode()
        req = urllib.request.Request(
            "https://www.youtube.com/youtubei/v1/browse?key=" + key.group(1),
            data=body,
            headers={"User-Agent": UA, "Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                more = json.loads(r.read())
        except (urllib.error.URLError, ValueError):
            break
        before = len(found)
        _walk(more, found, tokens)
        if len(found) == before:
            break
        time.sleep(0.5)
    return found


def publish_date(video_id):
    """ISO date of upload from the watch page, or None."""
    html = _page("https://www.youtube.com/watch?v=" + video_id)
    m = re.search(r'"publishDate":"([^"]+)"', html) or re.search(
        r'itemprop="uploadDate" content="([^"]+)"', html
    )
    if not m:
        return None
    try:
        d = datetime.fromisoformat(m.group(1))
    except ValueError:
        return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return d.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def read_feed():
    for wait in (0, 20, 40, 80, 120):  # YouTube sometimes answers 503
        time.sleep(wait)
        status, body = _get(FEED)
        if status == 200:
            break
    if status != 200:
        print("RSS feed answered %s (skipped)" % status)
        return []
    root = ET.fromstring(body)
    got = []
    for e in root.findall("a:entry", NS):
        vid = e.findtext("yt:videoId", namespaces=NS)
        title = (e.findtext("a:title", namespaces=NS) or "").strip()
        when = e.findtext("a:published", namespaces=NS)
        if vid and ID_RE.match(vid) and title and when:
            got.append({"id": vid, "title": title[:300], "published_at": when})
    return got


def main():
    old = {}
    if OUT.exists():
        for v in json.loads(OUT.read_text(encoding="utf-8")).get("videos", []):
            old[v["id"]] = v
    merged = dict(old)

    candidates = {}  # id -> (title, is_short or None, published_at or None)
    for v in read_feed():
        candidates[v["id"]] = (v["title"], None, v["published_at"])
    got_any = bool(candidates)
    for tab, flag in (("shorts", True), ("videos", False)):
        tab_videos = read_tab(tab)
        print("%s tab: %s" % (tab, "unreadable" if tab_videos is None else len(tab_videos)))
        if tab_videos is None:
            continue
        got_any = got_any or bool(tab_videos)
        for vid, title in tab_videos:
            if ID_RE.match(vid) and title.strip():
                prev = candidates.get(vid)
                if prev and prev[1] is True:
                    flag = True  # the Shorts tab wins
                candidates[vid] = (title.strip()[:300], flag, prev[2] if prev else None)
    if not got_any:
        raise SystemExit("YouTube gave no videos at all; videos.json not changed")

    for vid, (title, flag, when) in candidates.items():
        prev = old.get(vid, {})
        if flag is None:
            flag = prev.get("is_short")
        if flag is None:
            flag = is_short(vid)
        when = when or prev.get("published_at")
        if when is None:
            when = publish_date(vid)
            time.sleep(0.5)
        if when is None:
            print("skipped %s: no upload date" % vid)
            continue
        item = {"id": vid, "title": title, "published_at": when}
        if flag is not None:
            item["is_short"] = flag
        merged[vid] = item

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
