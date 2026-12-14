# wayback-archiver

Two small Python scripts for recovering a website that has gone offline, using
copies kept by the Internet Archive's [Wayback Machine](https://web.archive.org/).

1. **`wayback_scrape.py`** lists every archived HTML page of a domain, downloads
   the original snapshots, and extracts each post's title, date and text into a
   Markdown file.
2. **`build_archive.py`** turns those Markdown files into one self-contained
   HTML page: posts grouped by category and sorted newest first, with search, a
   reader view and a shareable link for each article.

They work best on WordPress-style blogs, but handle most sites whose articles
sit in an `<article>` or `.entry-content` block.

## Install

Python 3.8 or later.

```bash
pip install -r requirements.txt
```

`beautifulsoup4` is only needed for text extraction. Without it the scraper
still downloads the HTML.

## 1. Scrape

```bash
python wayback_scrape.py example.com
```

This creates `example_com_wayback/`:

```
example_com_wayback/
├── html/        original HTML snapshots (no Wayback toolbar)
├── posts/       one Markdown file per extracted post
├── index.csv    every URL processed and its status
└── _errors.txt  URLs that failed after all retries (only if any)
```

| Option | Default | |
|---|---|---|
| `-o, --output DIR` | `./{domain}_wayback` | output folder |
| `--concurrency N` | 3 | parallel downloads |
| `--delay SECONDS` | 0.5 | pause after each download |
| `--limit N` | none | stop after N URLs, for a test run |
| `--html-only` | off | skip text extraction |

Run the same command again to resume: snapshots already in `html/` are not
downloaded again.

The Internet Archive is a non-profit with limited capacity. Keep concurrency
low on large sites. If you see many `429` messages, use `--concurrency 1
--delay 2`.

### What gets extracted

- Subdomains are included (`matchType=domain`); feeds, `wp-admin`, `wp-json`,
  assets and similar are skipped.
- For each URL, one capture is used: the first one the CDX API returns.
- Category, tag, author and pagination pages are kept as HTML but not turned
  into posts.
- The date comes from a `<time datetime>` element, or from `/YYYY/MM/` in the
  URL.
- Each Markdown file has this header, which `build_archive.py` reads:

  ```markdown
  # Post title

  **Date:** 2021-03-04

  **Original URL:** https://example.com/news/post-title/
  **Snapshot:** https://web.archive.org/web/20210305120000/https://example.com/news/post-title/

  ---
  ```

File names come from the URL path, with `/` replaced by `__`. So
`/news/post-title/` becomes `news__post-title.md`, and the first part becomes
the category in the HTML archive.

## 2. Build the HTML archive

```bash
python build_archive.py -i example_com_wayback/posts --title "Example archive"
```

The result, `archive.html`, needs no server: open it in a browser, or put it on
any static host.

| Option | |
|---|---|
| `-i, --input DIR` | folder of `.md` posts (required) |
| `-o, --output FILE` | default `archive.html`, or `archive_{lang}.html` with `--lang` |
| `-c, --categories A B …` | keep only these categories (default: all) |
| `-l, --lang XX` | keep only posts in this language |
| `--default-lang XX` | language of posts with no language marker |
| `--title`, `--subtitle` | header text |
| `--logo URL`, `--cover URL` | header images |

**Dates.** The post's `**Date:**` line is used first. Failing that, the script
looks for a date in the text: `3 October 2023` (month names in English,
Italian, French and Spanish), `03/10/2023` (day first) or `2023-10-03`. The
last resort is the date of the Wayback snapshot.

**Languages.** A post's language is read from a file-name prefix (`fr_…`), a
`/fr/` path segment, an `fr.` subdomain or `?lang=fr`. Posts with none of these
count as `--default-lang`. For a site whose main language is Italian and whose
translations sit under `/en/`:

```bash
python build_archive.py -i posts --lang it --default-lang it -o archive_it.html
python build_archive.py -i posts --lang en --default-lang it -o archive_en.html
```

**Appearance.** Colours, fonts and spacing are in the `CONFIG` dictionary at
the top of `build_archive.py`. All interface text is in `UI`, so you can
translate the page by editing that dictionary.

**HTML bodies.** A post whose body begins with `<!-- HTML -->` is shown as
HTML, not as plain text. This lets a later step keep the original formatting
and images. That HTML goes into the page unescaped, so only use it with
content you trust.

## Licence

MIT. See [LICENSE](LICENSE).
