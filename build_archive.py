#!/usr/bin/env python3
"""
build_archive.py

Turn the Markdown posts written by wayback_scrape.py into a single,
self-contained HTML page: posts grouped by category, newest first, with
search, a reader view, image lightbox and a shareable link per article.

- Category comes from the file name (the part before the first "__"),
  i.e. the first segment of the original URL path.
- Date: the post's **Date:** line, else a date found in the text, else the
  Wayback snapshot date.
- Optional language filter, based on file-name prefixes (en_, fr_...),
  /xx/ URL segments, xx. subdomains or ?lang=xx.

Usage:
    python build_archive.py -i ./example_com_wayback/posts
    python build_archive.py -i ./posts --lang fr --default-lang en -o archive_fr.html
    python build_archive.py -i ./posts --categories news reports --title "My archive"
"""

import argparse
import html as html_lib
import json
import re
import unicodedata
from datetime import datetime
from pathlib import Path
from urllib.parse import parse_qs, urlparse


# ═══════════════════════════════════════════════════════════════════════════
# Appearance. Edit here, or override title/subtitle/logo/cover on the CLI.
# ═══════════════════════════════════════════════════════════════════════════

CONFIG = {
    "title": "Web archive",
    "subtitle": "Articles recovered from web.archive.org",

    # Image URLs (absolute). Leave empty to disable.
    "logo_url": "",          # shown above the title
    "cover_url": "",         # background strip behind the header
    "cover_overlay": 0.55,   # darkening over the cover (0 = none, 1 = black)

    "color_primary": "#667eea",
    "color_secondary": "#764ba2",
    "color_text_primary": "#333333",
    "color_text_secondary": "#999999",
    "color_bg": "#f8f9fa",
    "color_border": "#dee2e6",

    "gradient_start": "#667eea",
    "gradient_end": "#764ba2",

    "post_border_color": "#667eea",
    "button_active_bg": "#667eea",
    "button_active_text": "white",

    "font_family": "'Segoe UI', Tahoma, Geneva, Verdana, sans-serif",

    "header_padding": "40px 20px",
    "content_padding": "30px 20px",
    "post_padding": "20px",
}

# Interface text, so the page can be localised without touching the template.
UI = {
    "language": "Language",
    "search": "Search posts...",
    "show_all": "Show all",
    "read_more": "Read more →",
    "date": "Date",
    "archived_version": "Archived version",
    "view_on_wayback": "View on the Wayback Machine",
    "original_url": "Original URL",
    "copy_link": "🔗 Copy link to this article",
    "link_copied": "✓ Link copied!",
    "total_posts": "Total posts",
    "categories": "Categories",
    "archived_from": "Archived from",
    "unknown_date": "(unknown date)",
    "untitled": "(untitled)",
    "misc_category": "Misc",
}

LANG_NAMES = {
    "it": "Italiano", "en": "English", "fr": "Français",
    "de": "Deutsch", "es": "Español", "ar": "العربية",
}

# Month names recognised when looking for a date in the article text.
MONTHS = {
    # English
    "january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6,
    "july": 7, "august": 8, "september": 9, "october": 10, "november": 11, "december": 12,
    # Italian
    "gennaio": 1, "febbraio": 2, "marzo": 3, "aprile": 4, "maggio": 5, "giugno": 6,
    "luglio": 7, "agosto": 8, "settembre": 9, "ottobre": 10, "novembre": 11, "dicembre": 12,
    # French
    "janvier": 1, "février": 2, "fevrier": 2, "mars": 3, "avril": 4, "mai": 5, "juin": 6,
    "juillet": 7, "août": 8, "aout": 8, "septembre": 9, "octobre": 10, "novembre": 11,
    "décembre": 12, "decembre": 12,
    # Spanish
    "enero": 1, "febrero": 2, "abril": 4, "mayo": 5, "junio": 6, "julio": 7,
    "agosto": 8, "septiembre": 9, "octubre": 10, "noviembre": 11, "diciembre": 12,
}

# Field labels written by wayback_scrape.py. The Italian ones are read too,
# for folders produced by earlier versions of the script.
DATE_LABELS = ("**Date:**", "**Data:**")
URL_LABELS = ("**Original URL:**", "**URL originale:**")
SNAPSHOT_LABELS = ("**Snapshot:**",)

# A post body starting with this marker is treated as HTML, not plain text.
HTML_MARKER = "<!-- HTML -->"

# ═══════════════════════════════════════════════════════════════════════════


def make_slug(title):
    """Readable slug for direct article links: 'Café news!' -> 'cafe-news'."""
    s = unicodedata.normalize("NFKD", title.lower())
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    s = re.sub(r"[^a-z0-9\s-]", "", s)
    s = re.sub(r"[\s_]+", "-", s).strip("-")
    return s[:60].strip("-") or "article"


def extract_category_from_filename(filename):
    """news__some-post.md -> 'News'; files without a prefix go to Misc."""
    name = re.sub(r"^[a-z]{2}_(?!_)", "", filename.lower())  # drop a language prefix
    match = re.match(r"([a-z-]+)__", name)
    if match:
        return match.group(1).replace("-", " ").title()
    return UI["misc_category"]


def extract_date_from_text(text):
    """Look for a publication date near the start or end of the text.

    Recognises "3 October 2023" (in the languages in MONTHS),
    "03/10/2023", "3-10-2023" (day first) and "2023-10-03".
    Returns a datetime or None.
    """
    snippet = text[:1500] + "\n" + text[-1500:]

    m = re.search(
        r"\b(\d{1,2})\s+(" + "|".join(MONTHS) + r")\s+(\d{4})\b",
        snippet, re.IGNORECASE,
    )
    if m:
        try:
            return datetime(int(m.group(3)), MONTHS[m.group(2).lower()], int(m.group(1)))
        except ValueError:
            pass

    m = re.search(r"\b(\d{1,2})[/-](\d{1,2})[/-](\d{4})\b", snippet)
    if m:
        try:
            return datetime(int(m.group(3)), int(m.group(2)), int(m.group(1)))
        except ValueError:
            pass

    m = re.search(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b", snippet)
    if m:
        try:
            return datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            pass

    return None


def post_language(md_file, url):
    """Language marked on a post, or None if nothing marks it."""
    m = re.match(r"([a-z]{2})_", md_file.name.lower())
    if m:
        return m.group(1)
    if url:
        parsed = urlparse(url)
        m = re.match(r"/([a-z]{2})/", parsed.path.lower())
        if m:
            return m.group(1)
        m = re.match(r"([a-z]{2})\.", parsed.netloc.lower())
        if m and m.group(1) != "www":
            return m.group(1)
        lang = parse_qs(parsed.query).get("lang", [""])[0].lower()
        if lang:
            return lang
    return None


def _field(line, labels):
    for label in labels:
        if label in line:
            return line.replace(label, "").strip()
    return None


def parse_post(md_file):
    """Read title, date, URL, category and body from one Markdown post."""
    text = md_file.read_text(encoding="utf-8", errors="ignore")
    lines = text.split("\n")

    title = lines[0].lstrip("#").strip() if lines and lines[0].startswith("#") else ""

    date = url = snapshot = None
    for line in lines[1:15]:
        value = _field(line, DATE_LABELS)
        if value is not None:
            try:
                date = datetime.strptime(value, "%Y-%m-%d")
            except ValueError:
                date = None
        value = _field(line, URL_LABELS)
        if value is not None:
            url = value
        value = _field(line, SNAPSHOT_LABELS)
        if value is not None:
            snapshot = value

    category = extract_category_from_filename(md_file.name)

    if "---" in text:
        body = text.split("---", 1)[1].strip()
    else:
        body = "\n".join(lines[15:]).strip()

    is_html = body.startswith(HTML_MARKER)
    if is_html:
        body = body[len(HTML_MARKER):].strip()
        plain = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", body)).strip()
    else:
        plain = body

    # Date priority: explicit **Date:** line, then the text, then the snapshot.
    date_source = "markdown" if date else "wayback"
    if not date:
        date_from_text = extract_date_from_text(plain)
        if date_from_text:
            date, date_source = date_from_text, "text"
        elif snapshot:
            m = re.search(r"/web/(\d{8})", snapshot)
            if m:
                try:
                    date = datetime.strptime(m.group(1), "%Y%m%d")
                except ValueError:
                    date = None

    preview = plain[:400] + ("..." if len(plain) > 400 else "")

    return {
        "filename": md_file.name,
        "title": title or UI["untitled"],
        "date": date,
        "date_str": date.strftime("%Y-%m-%d") if date else UI["unknown_date"],
        "date_source": date_source,
        "url": url,
        "snapshot": snapshot,
        "category": category,
        "body": body,
        "is_html": is_html,
        "preview": preview,
    }


def build_archive(posts_dir, output_file, target_lang=None, default_lang=None,
                  only_categories=None):
    """Read the posts, apply the filters and write the HTML page."""
    posts_path = Path(posts_dir)
    if not posts_path.exists():
        print(f"[!] Folder {posts_dir} not found")
        return

    if target_lang:
        print(f"[*] Reading posts, keeping language: {target_lang}")
    if only_categories:
        print(f"[*] Keeping categories: {', '.join(only_categories)}")
    allowed = {c.lower() for c in only_categories} if only_categories else None

    posts, skipped_lang, skipped_cat = [], 0, 0
    for md_file in sorted(posts_path.glob("*.md")):
        try:
            post = parse_post(md_file)
        except Exception as e:
            print(f"[!] Could not parse {md_file.name}: {e}")
            continue
        if target_lang:
            lang = post_language(md_file, post["url"]) or default_lang
            if lang != target_lang:
                skipped_lang += 1
                continue
        if allowed is not None and post["category"].lower() not in allowed:
            skipped_cat += 1
            continue
        posts.append(post)

    print(f"[*] Kept {len(posts)} posts")
    if skipped_lang:
        print(f"[*] Skipped {skipped_lang} posts in other languages")
    if skipped_cat:
        print(f"[*] Skipped {skipped_cat} posts in other categories")
    if not posts:
        print("[!] No posts match these filters")
        return

    # Unique slug per post, for direct links.
    seen_slugs = {}
    for post in posts:
        base = make_slug(post["title"])
        if base in seen_slugs:
            seen_slugs[base] += 1
            post["slug"] = f"{base}-{seen_slugs[base]}"
        else:
            seen_slugs[base] = 1
            post["slug"] = base

    # Group by category, newest first within each.
    by_category = {}
    for post in posts:
        by_category.setdefault(post["category"], []).append(post)
    for cat_posts in by_category.values():
        cat_posts.sort(key=lambda p: p["date"] or datetime.min, reverse=True)

    categories = sorted(by_category)
    print(f"[*] Categories: {', '.join(categories)}")

    html = generate_html(by_category, categories, posts, target_lang or default_lang or "en")

    output = Path(output_file)
    output.write_text(html, encoding="utf-8")
    print(f"[✓] Archive written to: {output}")
    print(f"    Open in a browser: file://{output.absolute()}")


def generate_html(by_category, categories, all_posts, lang_code):
    """Render the interactive archive page from CONFIG and UI."""

    posts_json = json.dumps(all_posts, default=str, ensure_ascii=True)
    posts_json = posts_json.replace("</", "<\\/").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
    ui_json = json.dumps(UI, ensure_ascii=True).replace("</", "<\\/")

    cat_buttons = "".join(
        f'<button class="cat-btn" onclick="filterCategory(\'{cat}\', this)">{html_lib.escape(cat)} ({len(by_category[cat])})</button>'
        for cat in categories
    )

    posts_html = ""
    for cat in categories:
        posts_html += f'<div class="category-section" id="cat-{html_lib.escape(cat)}">\n'
        posts_html += f"<h2>{html_lib.escape(cat)}</h2>\n"
        for post in by_category[cat]:
            safe_title = html_lib.escape(post['title'])
            safe_preview = html_lib.escape(post['preview'])
            safe_filename = html_lib.escape(post['filename'], quote=True)
            safe_slug = html_lib.escape(post.get('slug', ''), quote=True)
            posts_html += f"""<div class="post-item" data-filename="{safe_filename}" data-slug="{safe_slug}" id="art-{safe_slug}">
<div class="post-header">
    <h3>{safe_title}</h3>
    <span class="post-date">{post['date_str']}</span>
</div>
<div class="post-preview">{safe_preview}</div>
<a href="#art-{safe_slug}" class="post-link">{UI['read_more']}</a>
</div>
"""
        posts_html += "</div>\n"

    modal_html = """<div id="postModal" class="modal">
<div class="modal-content">
    <span class="close" onclick="closePost()">&times;</span>
    <div id="postContent"></div>
</div>
</div>
<div id="lightbox" class="lightbox">
    <img id="lightbox-img" src="" alt="">
</div>"""

    lang_name = LANG_NAMES.get(lang_code, lang_code.upper())

    c = CONFIG
    
    html = f"""<!DOCTYPE html>
<html lang="{lang_code}">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>{html_lib.escape(c['title'])} ({lang_name})</title>
    <style>
        * {{
            margin: 0;
            padding: 0;
            box-sizing: border-box;
        }}

        body {{
            font-family: {c['font_family']};
            background: linear-gradient(135deg, {c['gradient_start']} 0%, {c['gradient_end']} 100%);
            min-height: 100vh;
            padding: 20px;
        }}

        .container {{
            max-width: 1200px;
            margin: 0 auto;
            background: white;
            border-radius: 10px;
            box-shadow: 0 10px 40px rgba(0,0,0,0.2);
            overflow: hidden;
        }}

        header {{
            background: linear-gradient(135deg, {c['gradient_start']} 0%, {c['gradient_end']} 100%);
            color: white;
            padding: {c['header_padding']};
            text-align: center;
            position: relative;
        }}

        /* Cover image as a strip behind the header */
        header.has-cover {{
            background-image: linear-gradient(rgba(0,0,0,{c['cover_overlay']}), rgba(0,0,0,{c['cover_overlay']})), url('{c['cover_url']}');
            background-size: cover;
            background-position: center;
        }}

        header .header-logo {{
            max-height: 90px;
            max-width: 80%;
            margin-bottom: 15px;
            filter: drop-shadow(0 2px 8px rgba(0,0,0,0.3));
        }}

        header h1 {{
            font-size: 2.5em;
            margin-bottom: 10px;
            text-shadow: 0 2px 6px rgba(0,0,0,0.25);
        }}

        header p {{
            font-size: 1.1em;
            opacity: 0.95;
            text-shadow: 0 1px 4px rgba(0,0,0,0.25);
        }}

        .lang-badge {{
            display: inline-block;
            background: rgba(255,255,255,0.3);
            padding: 5px 15px;
            border-radius: 20px;
            margin-top: 10px;
            font-weight: 600;
        }}

        .controls {{
            padding: 20px;
            background: {c['color_bg']};
            border-bottom: 0.5px solid {c['color_border']};
            display: flex;
            gap: 10px;
            flex-wrap: wrap;
            align-items: center;
        }}

        .search-box {{
            flex: 1;
            min-width: 250px;
        }}

        .search-box input {{
            width: 100%;
            padding: 10px 15px;
            border: 1px solid #ddd;
            border-radius: 5px;
            font-size: 1em;
        }}

        .search-box input:focus {{
            outline: none;
            border-color: {c['color_primary']};
            box-shadow: 0 0 5px rgba(102, 126, 234, 0.5);
        }}

        .categories {{
            display: flex;
            gap: 8px;
            flex-wrap: wrap;
            align-items: center;
        }}

        .cat-btn {{
            padding: 8px 16px;
            border: 2px solid {c['color_primary']};
            background: white;
            color: {c['color_primary']};
            border-radius: 20px;
            cursor: pointer;
            font-weight: 600;
            transition: all 0.3s;
            font-size: 0.95em;
        }}

        .cat-btn:hover {{
            background: {c['color_primary']};
            color: white;
            transform: translateY(-2px);
        }}

        .cat-btn.active {{
            background: {c['color_primary']};
            color: white;
        }}

        .content {{
            padding: {c['content_padding']};
        }}

        .category-section {{
            margin-bottom: 40px;
        }}

        .category-section h2 {{
            font-size: 1.8em;
            color: {c['color_primary']};
            border-bottom: 3px solid {c['color_primary']};
            padding-bottom: 10px;
            margin-bottom: 20px;
        }}

        .post-item {{
            background: {c['color_bg']};
            padding: {c['post_padding']};
            margin-bottom: 15px;
            border-left: 4px solid {c['post_border_color']};
            border-radius: 5px;
            transition: all 0.3s;
            cursor: pointer;
        }}

        .post-item:hover {{
            box-shadow: 0 5px 15px rgba(0,0,0,0.1);
            transform: translateX(5px);
        }}

        .post-header {{
            display: flex;
            justify-content: space-between;
            align-items: flex-start;
            gap: 15px;
            margin-bottom: 10px;
        }}

        .post-header h3 {{
            color: {c['color_text_primary']};
            font-size: 1.3em;
            flex: 1;
        }}

        .post-date {{
            color: {c['color_text_secondary']};
            font-size: 0.9em;
            white-space: nowrap;
            background: white;
            padding: 4px 10px;
            border-radius: 3px;
        }}

        .post-preview {{
            color: {c['color_text_secondary']};
            line-height: 1.6;
            margin-bottom: 12px;
            font-size: 0.95em;
        }}

        .post-link {{
            color: {c['color_primary']};
            text-decoration: none;
            font-weight: 600;
            transition: all 0.3s;
        }}

        .post-link:hover {{
            color: {c['color_secondary']};
            text-decoration: underline;
        }}

        .hidden {{
            display: none;
        }}

        .modal {{
            display: none;
            position: fixed;
            z-index: 1000;
            left: 0;
            top: 0;
            width: 100%;
            height: 100%;
            overflow: auto;
            background-color: rgba(0, 0, 0, 0.7);
        }}

        .modal.show {{
            display: flex;
            align-items: center;
            justify-content: center;
        }}

        .modal-content {{
            background-color: white;
            padding: 30px;
            border-radius: 10px;
            width: 90%;
            max-width: 800px;
            max-height: 90vh;
            overflow-y: auto;
            position: relative;
            box-shadow: 0 10px 40px rgba(0,0,0,0.3);
        }}

        .close {{
            position: absolute;
            right: 20px;
            top: 20px;
            font-size: 28px;
            font-weight: bold;
            color: #aaa;
            cursor: pointer;
            transition: color 0.3s;
        }}

        .close:hover {{
            color: #000;
        }}

        #postContent h1 {{
            color: {c['color_primary']};
            margin-bottom: 10px;
            font-size: 2em;
        }}

        #postContent .post-meta {{
            color: {c['color_text_secondary']};
            margin-bottom: 20px;
            font-size: 0.95em;
            border-bottom: 1px solid {c['color_border']};
            padding-bottom: 15px;
        }}

        #postContent {{
            line-height: 1.8;
            color: {c['color_text_primary']};
            font-size: 1em;
        }}

        #postContent a {{
            color: {c['color_primary']};
            text-decoration: underline;
        }}

        .post-body img {{
            max-width: 100%;
            height: auto;
            border-radius: 5px;
            margin: 15px 0;
            display: block;
            cursor: zoom-in;
        }}

        .lightbox {{
            display: none;
            position: fixed;
            z-index: 2000;
            left: 0;
            top: 0;
            width: 100%;
            height: 100%;
            background: rgba(0,0,0,0.9);
            cursor: zoom-out;
        }}

        .lightbox.show {{
            display: flex;
            align-items: center;
            justify-content: center;
        }}

        .lightbox img {{
            max-width: 92%;
            max-height: 92%;
            border-radius: 5px;
            box-shadow: 0 0 40px rgba(0,0,0,0.5);
        }}

        .copy-link-btn {{
            margin-top: 25px;
            padding: 10px 18px;
            background: {c['color_primary']};
            color: #fff;
            border: none;
            border-radius: 6px;
            font-size: 0.9em;
            cursor: pointer;
            transition: opacity 0.2s;
        }}

        .copy-link-btn:hover {{
            opacity: 0.85;
        }}

        .post-body p {{
            margin: 0 0 15px;
        }}

        .post-body h2, .post-body h3, .post-body h4 {{
            color: {c['color_primary']};
            margin: 20px 0 10px;
        }}

        .post-body blockquote {{
            border-left: 4px solid {c['color_primary']};
            padding-left: 15px;
            margin: 15px 0;
            color: {c['color_text_secondary']};
            font-style: italic;
        }}

        footer {{
            background: {c['color_bg']};
            padding: 20px;
            text-align: center;
            color: {c['color_text_secondary']};
            border-top: 0.5px solid {c['color_border']};
            font-size: 0.9em;
        }}

        .stats {{
            color: {c['color_text_secondary']};
            font-size: 0.95em;
        }}

        @media (max-width: 768px) {{
            header h1 {{ font-size: 1.8em; }}
            .controls {{
                flex-direction: column;
            }}
            .search-box {{
                width: 100%;
            }}
            .categories {{
                width: 100%;
                justify-content: center;
            }}
            .post-header {{
                flex-direction: column;
            }}
            .post-date {{
                width: 100%;
            }}
        }}
    </style>
</head>
<body>
    <div class="container">
        <header class="{'has-cover' if c.get('cover_url') else ''}">
            {f'<img src="{c["logo_url"]}" alt="Logo" class="header-logo">' if c.get('logo_url') else ''}
            <h1>{html_lib.escape(c['title'])}</h1>
            <p>{html_lib.escape(c['subtitle'])}</p>
            <div class="lang-badge">{UI['language']}: {lang_name}</div>
        </header>

        <div class="controls">
            <div class="search-box">
                <input type="text" id="searchInput" placeholder="🔍 {UI['search']}" onkeyup="searchPosts()">
            </div>
            <div class="categories">
                <button class="cat-btn active" onclick="filterCategory('all', this)">{UI['show_all']}</button>
                {cat_buttons}
            </div>
        </div>

        <div class="content">
            {posts_html}
        </div>

        {modal_html}

        <footer>
            <div class="stats">
                <strong>{UI['total_posts']}:</strong> {len(all_posts)} |
                <strong>{UI['categories']}:</strong> {len(categories)} |
                <strong>{UI['language']}:</strong> {lang_name} |
                <strong>{UI['archived_from']}:</strong> web.archive.org
            </div>
        </footer>
    </div>

    <script>
        const postsData = {posts_json};
        const UI = {ui_json};
        let currentFilter = 'all';

        function filterCategory(category, button) {{
            currentFilter = category;
            updateDisplay();
            
            document.querySelectorAll('.cat-btn').forEach(btn => {{
                btn.classList.remove('active');
            }});
            button.classList.add('active');
        }}

        function searchPosts() {{
            const query = document.getElementById('searchInput').value.toLowerCase();
            const sections = document.querySelectorAll('.category-section');
            
            sections.forEach(section => {{
                const posts = section.querySelectorAll('.post-item');
                let visibleCount = 0;
                
                posts.forEach(post => {{
                    const title = post.querySelector('h3').textContent.toLowerCase();
                    const preview = post.querySelector('.post-preview').textContent.toLowerCase();
                    
                    if (title.includes(query) || preview.includes(query)) {{
                        post.classList.remove('hidden');
                        visibleCount++;
                    }} else {{
                        post.classList.add('hidden');
                    }}
                }});
                
                if (visibleCount === 0 && query !== '') {{
                    section.classList.add('hidden');
                }} else {{
                    section.classList.remove('hidden');
                }}
            }});
        }}

        function updateDisplay() {{
            const sections = document.querySelectorAll('.category-section');
            sections.forEach(section => {{
                const cat = section.id.replace('cat-', '');
                if (currentFilter === 'all' || currentFilter === cat) {{
                    section.classList.remove('hidden');
                }} else {{
                    section.classList.add('hidden');
                }}
            }});
        }}

        function escapeHtml(str) {{
            const div = document.createElement('div');
            div.textContent = str;
            return div.innerHTML;
        }}

        function showPost(filename, updateUrl) {{
            const post = postsData.find(p => p.filename === filename);
            if (!post) return;
            
            let content = '<h1>' + escapeHtml(post.title) + '</h1>';
            content += '<div class="post-meta">';
            content += '<strong>' + UI.date + ':</strong> ' + escapeHtml(post.date_str) + '<br>';
            if (post.snapshot) {{
                content += '<strong>' + UI.archived_version + ':</strong> <a href="' + encodeURI(post.snapshot) + '" target="_blank" rel="noopener">' + UI.view_on_wayback + '</a>';
            }} else if (post.url) {{
                content += '<strong>' + UI.original_url + ':</strong> <a href="' + encodeURI(post.url) + '" target="_blank" rel="noopener">' + escapeHtml(post.url) + '</a>';
            }}
            content += '</div>';
            if (post.is_html) {{
                content += '<div class="post-body">' + post.body + '</div>';
            }} else {{
                content += '<div class="post-body">' + escapeHtml(post.body).replace(/\\n/g, '<br><br>') + '</div>';
            }}
            content += '<button class="copy-link-btn" onclick="copyArticleLink()">' + UI.copy_link + '</button>';
            
            document.getElementById('postContent').innerHTML = content;
            document.getElementById('postModal').classList.add('show');
            // Put the article's slug in the URL, so the link can be shared
            if (updateUrl !== false && post.slug) {{
                history.replaceState(null, '', '#art-' + post.slug);
            }}
        }}

        document.querySelectorAll('.post-item').forEach(function(item) {{
            item.addEventListener('click', function() {{
                showPost(item.getAttribute('data-filename'));
            }});
        }});

        function closePost() {{
            document.getElementById('postModal').classList.remove('show');
            // Back to the plain archive URL
            history.replaceState(null, '', window.location.pathname);
        }}

        function copyArticleLink() {{
            const url = window.location.href;
            navigator.clipboard.writeText(url).then(function() {{
                const btn = document.querySelector('.copy-link-btn');
                if (btn) {{
                    const orig = btn.textContent;
                    btn.textContent = UI.link_copied;
                    setTimeout(function() {{ btn.textContent = orig; }}, 2000);
                }}
            }});
        }}

        // On load, open the article named in #art-slug, if any
        function openFromHash() {{
            const hash = window.location.hash;
            if (hash && hash.startsWith('#art-')) {{
                const slug = hash.substring(5);
                const post = postsData.find(p => p.slug === slug);
                if (post) {{
                    showPost(post.filename, false);
                    const el = document.getElementById('art-' + slug);
                    if (el) el.scrollIntoView({{behavior: 'smooth', block: 'center'}});
                }}
            }}
        }}
        window.addEventListener('load', openFromHash);

        window.onclick = function(event) {{
            const modal = document.getElementById('postModal');
            if (event.target == modal) {{
                closePost();
            }}
        }}

        // Image lightbox: click an image in a post to enlarge it
        document.addEventListener('click', function(event) {{
            const t = event.target;
            if (t.tagName === 'IMG' && t.closest('.post-body')) {{
                event.stopPropagation();
                const lb = document.getElementById('lightbox');
                document.getElementById('lightbox-img').src = t.src;
                lb.classList.add('show');
            }} else if (t.id === 'lightbox' || t.id === 'lightbox-img') {{
                document.getElementById('lightbox').classList.remove('show');
            }}
        }});

        document.addEventListener('keydown', function(e) {{
            if (e.key === 'Escape') {{
                document.getElementById('lightbox').classList.remove('show');
                closePost();
            }}
        }});
    </script>
</body>
</html>
"""
    return html


def main():
    ap = argparse.ArgumentParser(
        description="Build a browsable HTML archive from wayback_scrape.py posts."
    )
    ap.add_argument("-i", "--input", required=True,
                    help="folder of .md posts (the posts/ folder of a scrape)")
    ap.add_argument("-o", "--output", default=None,
                    help="output HTML file (default: archive.html, or archive_{lang}.html)")
    ap.add_argument("--lang", "-l", default=None,
                    help="keep only posts in this language (two-letter code)")
    ap.add_argument("--default-lang", default=None,
                    help="language of posts that carry no language marker, "
                         "usually the site's main language")
    ap.add_argument("--categories", "-c", nargs="+", default=None,
                    help="keep only these categories (default: all)")
    ap.add_argument("--logo", default=None, help="logo image URL")
    ap.add_argument("--cover", default=None, help="header cover image URL")
    ap.add_argument("--title", default=None, help="archive title")
    ap.add_argument("--subtitle", default=None, help="archive subtitle")
    args = ap.parse_args()

    for key, value in (("logo_url", args.logo), ("cover_url", args.cover),
                       ("title", args.title), ("subtitle", args.subtitle)):
        if value is not None:
            CONFIG[key] = value

    output_file = args.output or (f"archive_{args.lang}.html" if args.lang else "archive.html")
    build_archive(args.input, output_file, args.lang, args.default_lang, args.categories)


if __name__ == "__main__":
    main()
