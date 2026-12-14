#!/usr/bin/env python3
"""
wayback_scrape.py

Download every archived HTML page of a domain from the Internet Archive's
Wayback Machine, and extract the text of each post (title, date, body) into
Markdown files.

Built for WordPress-style blogs, but works on most sites whose articles live
in an <article> or .entry-content block.

Output:
    {domain}_wayback/
    ├── html/        original HTML snapshots (raw, without the Wayback toolbar)
    ├── posts/       extracted post content, one .md file per page
    ├── index.csv    every URL processed and what happened to it
    └── _errors.txt  URLs that failed after all retries (only if any)

Usage:
    python wayback_scrape.py example.com
    python wayback_scrape.py example.com --limit 50
    python wayback_scrape.py example.org --concurrency 1 --delay 2.0

Re-running the same command resumes: snapshots already in html/ are not
downloaded again.
"""

import argparse
import csv
import hashlib
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from urllib.parse import unquote, urlparse

try:
    import requests
except ImportError:
    sys.exit("Missing dependency 'requests'. Install with: pip install requests")

try:
    from bs4 import BeautifulSoup
    HAS_BS4 = True
except ImportError:
    HAS_BS4 = False

CDX_API = "https://web.archive.org/cdx/search/cdx"
# The "id_" suffix asks for the page as originally captured, without the
# Wayback toolbar or rewritten links.
SNAPSHOT_URL = "https://web.archive.org/web/{timestamp}id_/{url}"

HEADERS = {"User-Agent": "wayback-archiver/1.0 (personal archiving script)"}

# URLs that are not posts: feeds, APIs, admin pages, static assets.
SKIP_PATTERNS = re.compile(
    r"(/feed/?$|/wp-json|/wp-admin|/wp-login|\.xml$|/xmlrpc|/trackback|"
    r"/comment-page-|/wp-content/|/wp-includes/|\?replytocom=|/amp/?$)",
    re.IGNORECASE,
)

# Common containers for the body of a post, in order of preference.
CONTENT_SELECTORS = [
    "div.entry-content",
    "div.post-content",
    "article .entry-content",
    "article",
    "div#content",
    "div.content",
    "main",
]

TITLE_SELECTORS = ["h1.entry-title", "h1.post-title", "article h1", "h1", "title"]

MIN_BODY_CHARS = 200
# File-name length limit (bytes matter on most filesystems; non-ASCII
# characters take 2-4 bytes each, so stay well under 255).
MAX_NAME_CHARS = 100


def fetch_url_list(domain, limit=None):
    """Return one entry per unique archived HTML URL of the domain."""
    params = {
        "url": domain,
        "matchType": "domain",
        "output": "json",
        "fl": "original,timestamp,mimetype,statuscode",
        "filter": ["statuscode:200", "mimetype:text/html"],
        "collapse": "urlkey",
        "gzip": "false",
    }
    if limit:
        params["limit"] = str(limit)

    print(f"[*] Querying the CDX API for {domain} (this can take a while)...")
    # The CDX endpoint often answers 503/429 under load: back off and retry.
    for attempt in range(1, 6):
        try:
            r = requests.get(CDX_API, params=params, headers=HEADERS, timeout=300)
            if r.status_code not in (429, 500, 502, 503, 504):
                break
            reason = f"HTTP {r.status_code}"
        except requests.RequestException as e:
            reason = type(e).__name__
        if attempt == 5:
            sys.exit(f"[!] CDX API still failing after {attempt} attempts ({reason}).")
        wait = 15 * attempt
        print(f"[!] CDX API: {reason}, retrying in {wait}s ...")
        time.sleep(wait)
    r.raise_for_status()
    text = r.text.strip()
    rows = r.json() if text else []
    if not rows:
        return []
    header, data = rows[0], rows[1:]
    idx = {name: i for i, name in enumerate(header)}

    entries, seen = [], set()
    for row in data:
        url = row[idx["original"]]
        key = url.replace("http://", "https://").rstrip("/")
        if key in seen:
            continue
        seen.add(key)
        if SKIP_PATTERNS.search(url):
            continue
        entries.append({"url": url, "timestamp": row[idx["timestamp"]]})
    print(f"[*] Found {len(entries)} HTML URLs to fetch (feeds and assets excluded).")
    return entries


def url_to_filename(url, ext):
    """Safe, readable file name derived from the URL path.

    Path segments are joined with "__", so /news/some-post/ becomes
    news__some-post.md. build_archive.py uses the first segment as the
    post's category.
    """
    parsed = urlparse(url)
    path = unquote(parsed.path).strip("/") or "index"
    name = re.sub(r"[^\w/-]", "_", path).replace("/", "__")
    if parsed.query:
        name += "__" + re.sub(r"[^\w=-]", "_", unquote(parsed.query))
    # Long names are cut; a hash of the full URL keeps them distinct.
    if len(name) > MAX_NAME_CHARS:
        digest = hashlib.sha1(url.encode("utf-8")).hexdigest()[:10]
        name = name[:MAX_NAME_CHARS - 11] + "_" + digest
    return name + ext


def extract_post(html, url):
    """Extract title, date and body text from a page."""
    soup = BeautifulSoup(html, "html.parser")

    for tag in soup(["script", "style", "nav", "footer", "header", "aside", "form", "iframe"]):
        tag.decompose()

    title = None
    for sel in TITLE_SELECTORS:
        el = soup.select_one(sel)
        if el and el.get_text(strip=True):
            title = el.get_text(strip=True)
            break

    # Date: a <time datetime> element, else /YYYY/MM/ in the URL path.
    date = None
    el = soup.select_one("time[datetime]")
    if el:
        date = el.get("datetime", "")[:10]
    if not date:
        m = re.search(r"/(\d{4})/(\d{2})/", url)
        if m:
            date = f"{m.group(1)}-{m.group(2)}"

    body = None
    for sel in CONTENT_SELECTORS:
        el = soup.select_one(sel)
        if el:
            text = el.get_text("\n", strip=True)
            if len(text) > MIN_BODY_CHARS:
                body = text
                break
    if not body:
        body = soup.get_text("\n", strip=True)

    body = re.sub(r"\n{3,}", "\n\n", body)
    return title, date, body


def looks_like_post(url):
    """Heuristic: an article rather than a category, tag or listing page."""
    path = urlparse(url).path.lower()
    if re.search(r"/(category|tag|author|page)/", path):
        return False
    return path not in ("", "/")


def download_one(entry, out_html, out_posts, html_only, delay, max_retries=3):
    url, ts = entry["url"], entry["timestamp"]
    html_path = out_html / url_to_filename(url, ".html")

    if html_path.exists():
        html = html_path.read_text(encoding="utf-8", errors="ignore")
        status = "skipped"
    else:
        html, status = None, "error"
        snapshot = SNAPSHOT_URL.format(timestamp=ts, url=url)
        for attempt in range(1, max_retries + 1):
            try:
                r = requests.get(snapshot, headers=HEADERS, timeout=60)
                if r.status_code == 200:
                    html = r.text
                    html_path.write_text(html, encoding="utf-8", errors="ignore")
                    status = "ok"
                    time.sleep(delay)
                    break
                elif r.status_code == 429:
                    wait = 30 * attempt
                    print(f"[!] Rate limited (429), waiting {wait}s ...")
                    time.sleep(wait)
                elif r.status_code in (403, 404):
                    return ("missing", url, None)
                else:
                    time.sleep(2 * attempt)
            except requests.RequestException:
                time.sleep(2 * attempt)
        if html is None:
            return ("error", url, None)

    md_name = None
    if not html_only and HAS_BS4 and looks_like_post(url):
        try:
            title, date, body = extract_post(html, url)
            if body and len(body) > MIN_BODY_CHARS:
                md_name = url_to_filename(url, ".md")
                with (out_posts / md_name).open("w", encoding="utf-8") as f:
                    f.write(f"# {title or '(untitled)'}\n\n")
                    if date:
                        f.write(f"**Date:** {date}\n\n")
                    f.write(f"**Original URL:** {url}\n")
                    f.write(f"**Snapshot:** https://web.archive.org/web/{ts}/{url}\n\n")
                    f.write("---\n\n")
                    f.write(body + "\n")
        except Exception as e:  # one bad page should not stop the run
            print(f"[!] Could not extract {url}: {e}")

    return (status, url, md_name)


def main():
    ap = argparse.ArgumentParser(
        description="Download a site's archived pages from the Wayback Machine.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
examples:
  python wayback_scrape.py example.com
  python wayback_scrape.py example.com --limit 50
  python wayback_scrape.py example.org --concurrency 1 --delay 2.0
  python wayback_scrape.py blog.example.net -o ./saved_site
""",
    )
    ap.add_argument("domain", help="domain to download (e.g. example.com)")
    ap.add_argument("-o", "--output", default=None,
                    help="output folder (default: ./{domain}_wayback)")
    ap.add_argument("--concurrency", type=int, default=3,
                    help="parallel downloads (default: 3)")
    ap.add_argument("--delay", type=float, default=0.5,
                    help="pause in seconds after each download (default: 0.5)")
    ap.add_argument("--limit", type=int, default=None,
                    help="maximum number of URLs, for testing")
    ap.add_argument("--html-only", action="store_true",
                    help="download HTML only, skip post extraction")
    args = ap.parse_args()

    domain = args.domain.replace("https://", "").replace("http://", "").strip("/")
    out = Path(args.output or f"./{domain.replace('.', '_')}_wayback")

    if not args.html_only and not HAS_BS4:
        print("[!] beautifulsoup4 is not installed: text extraction is disabled.")
        print("    Install with: pip install beautifulsoup4")
        args.html_only = True

    out_html = out / "html"
    out_posts = out / "posts"
    out_html.mkdir(parents=True, exist_ok=True)
    out_posts.mkdir(parents=True, exist_ok=True)

    entries = fetch_url_list(domain, args.limit)
    if not entries:
        sys.exit("[!] No URLs found.")

    print(f"[*] Downloading {len(entries)} pages into '{out}' "
          f"({args.concurrency} workers, {args.delay}s delay)\n")

    stats = {"ok": 0, "skipped": 0, "missing": 0, "error": 0}
    errors, index_rows = [], []

    with ThreadPoolExecutor(max_workers=args.concurrency) as pool:
        futures = [
            pool.submit(download_one, e, out_html, out_posts, args.html_only, args.delay)
            for e in entries
        ]
        for done, fut in enumerate(as_completed(futures), start=1):
            status, url, md_name = fut.result()
            stats[status] += 1
            if status == "error":
                errors.append(url)
            else:
                index_rows.append({"url": url, "status": status, "post_file": md_name or ""})
            if done % 25 == 0 or done == len(entries):
                print(f"    {done}/{len(entries)}  (ok: {stats['ok']}, "
                      f"already present: {stats['skipped']}, "
                      f"missing: {stats['missing']}, errors: {stats['error']})")

    with (out / "index.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["url", "status", "post_file"])
        w.writeheader()
        w.writerows(sorted(index_rows, key=lambda r: r["url"]))

    if errors:
        (out / "_errors.txt").write_text("\n".join(errors), encoding="utf-8")

    n_posts = len(list(out_posts.glob("*.md")))
    print("\n[✓] Done.")
    print(f"    HTML downloaded: {stats['ok']} (already present: {stats['skipped']}, "
          f"missing: {stats['missing']}, errors: {stats['error']})")
    print(f"    Posts extracted to Markdown: {n_posts}")
    print(f"    Full index: {out / 'index.csv'}")
    if errors:
        print(f"    Failed URLs listed in: {out / '_errors.txt'}")


if __name__ == "__main__":
    main()
