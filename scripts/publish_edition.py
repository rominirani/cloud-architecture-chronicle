#!/usr/bin/env python3
"""Package and publish an edition of The Cloud & Architecture Chronicle to GitHub Pages (/docs).

Usage:
  python3 scripts/publish_edition.py --date 2026-12-17
  python3 scripts/publish_edition.py --date 2026-12-17 --push
  python3 scripts/publish_edition.py --date 2026-12-16 --html edition-2026-12-16-v2.html
"""

from __future__ import annotations

import argparse
import datetime as dt
import email.utils
import html
import json
import os
import re
import shutil
import subprocess
import sys

BASE_DIR = os.path.realpath(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DOCS_DIR = os.path.join(BASE_DIR, "docs")
SITE_BASE_URL = "https://rominirani.github.io/cloud-architecture-chronicle"
FEEDBACK_URL = "https://forms.gle/AYmdmG2pJhnoFja46"
SUBSTACK_URL = "https://gcptechnuggets.substack.com/s/the-cloud-and-architecture-chronicle"
CHROME_BIN = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
SIPS_BIN = "/usr/bin/sips"
GIT_BIN = "/usr/bin/git"

DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def esc(text: str) -> str:
    return html.escape(str(text), quote=True)


def safe_resolve_inside_base(rel_or_abs: str) -> str:
    candidate = rel_or_abs if os.path.isabs(rel_or_abs) else os.path.join(BASE_DIR, rel_or_abs)
    resolved = os.path.realpath(candidate)
    if resolved != BASE_DIR and not resolved.startswith(BASE_DIR + os.sep):
        raise ValueError(f"Path escapes workspace boundary: {rel_or_abs}")
    return resolved


def strip_tags(raw_html: str) -> str:
    cleaned = re.sub(r"<[^>]+>", " ", raw_html)
    cleaned = html.unescape(cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()


def extract_metadata(edition_date: str, raw_html: str) -> dict:
    vol_match = re.search(r"(Vol\.\s*[IVX]+,\s*No\.\s*\d+)", raw_html)
    vol_issue = vol_match.group(1) if vol_match else "Vol. I"

    date_match = re.search(
        r"<span>((?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday),\s+[A-Za-z]+\s+\d{1,2},\s+\d{4})</span>",
        raw_html,
    )
    if date_match:
        dateline = strip_tags(date_match.group(1))
    else:
        parsed = dt.date.fromisoformat(edition_date)
        dateline = parsed.strftime("%A, %B %-d, %Y")

    lead_match = re.search(r'<h2 class="lead-headline"[^>]*>(.*?)</h2>', raw_html, re.S)
    lead_headline = strip_tags(lead_match.group(1)) if lead_match else f"Edition {edition_date}"

    deck_match = re.search(r'<div class="lead-deck"[^>]*>(.*?)</div>', raw_html, re.S)
    lead_deck = strip_tags(deck_match.group(1)) if deck_match else ""

    # Pull 3 crisp page teasers from Inside This Edition if present
    teasers = []
    for m in re.finditer(
        r'<div class="index-item">\s*<div class="index-pg">(.*?)</div>(.*?)</div>',
        raw_html,
        re.S,
    ):
        pg = strip_tags(m.group(1))
        desc = strip_tags(m.group(2))
        if pg and desc:
            teasers.append(f"{pg}: {desc}")

    if not teasers:
        # Fallback: extract sub-headlines from Page 1 lower front page
        for m in re.finditer(r'<h3 class="sub-headline"[^>]*>(.*?)</h3>', raw_html, re.S):
            txt = strip_tags(m.group(1))
            if txt:
                teasers.append(txt)
        teasers = teasers[:3]

    # Check Learning Desk track & topic if present
    track_match = re.search(r'<span class="track-badge"[^>]*>(.*?)</span>', raw_html, re.S)
    desk_match = re.search(r'<h3 class="desk-topic"[^>]*>(.*?)</h3>', raw_html, re.S)
    learning_track = strip_tags(track_match.group(1)) if track_match else ""
    learning_topic = strip_tags(desk_match.group(1)) if desk_match else ""

    return {
        "date": edition_date,
        "volume_issue": vol_issue,
        "dateline": dateline,
        "lead_headline": lead_headline,
        "lead_deck": lead_deck,
        "teasers": teasers[:3],
        "learning_track": learning_track,
        "learning_topic": learning_topic,
    }


def compress_image_to_jpg(src_path: str, dst_jpg: str) -> None:
    os.makedirs(os.path.dirname(dst_jpg), exist_ok=True)
    subprocess.run(
        [SIPS_BIN, "-Z", "1200", "-s", "format", "jpeg", "-s", "formatOptions", "82", src_path, "--out", dst_jpg],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )


def build_web_reader_html(raw_html: str, meta: dict, pdf_filename: str) -> str:
    # Ensure viewport meta and OpenGraph/Twitter social preview tags exist
    og_tags = (
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f'<meta property="og:type" content="article">\n'
        f'<meta property="og:title" content="{esc(meta["volume_issue"])}: {esc(meta["lead_headline"])} | The Cloud &amp; Architecture Chronicle">\n'
        f'<meta property="og:description" content="{esc(meta["lead_deck"])}">\n'
        f'<meta property="og:url" content="{esc(SITE_BASE_URL)}/editions/{esc(meta["date"])}/">\n'
        f'<meta property="og:image" content="{esc(SITE_BASE_URL)}/assets/chronicle-hero.jpg">\n'
        '<meta name="twitter:card" content="summary_large_image">\n'
        f'<meta name="twitter:title" content="{esc(meta["volume_issue"])}: {esc(meta["lead_headline"])}">\n'
        f'<meta name="twitter:description" content="{esc(meta["lead_deck"])}">\n'
        f'<meta name="twitter:image" content="{esc(SITE_BASE_URL)}/assets/chronicle-hero.jpg">'
    )
    if 'name="viewport"' not in raw_html:
        raw_html = raw_html.replace(
            '<meta charset="utf-8">',
            '<meta charset="utf-8">\n' + og_tags,
            1,
        )

    # Open external https links in a new tab with noopener noreferrer for safe browser reading
    def add_target_blank(match: re.Match) -> str:
        tag = match.group(0)
        if "target=" in tag:
            return tag
        return tag[:-1] + ' target="_blank" rel="noopener noreferrer">'

    raw_html = re.sub(r'<a\b[^>]*href="https://[^"]+"[^>]*>', add_target_blank, raw_html)

    # Inject tasteful @media screen newsprint desk framing (completely hidden in @media print)
    web_css = """
  /* Web Reader Chrome (screen only; print stays exact 4-page US Letter PDF) */
  .web-toolbar {
    display: none;
  }

  @media screen {
    html, body {
      background: #E4DEC9;
    }

    body {
      padding-bottom: 36px;
    }

    .web-toolbar {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: space-between;
      gap: 10px;
      position: sticky;
      top: 0;
      z-index: 100;
      background: #181715;
      color: #FAF6EC;
      padding: 9px 18px;
      border-bottom: 3px solid #8B261D;
      font-family: 'Helvetica Neue', Arial, sans-serif;
      font-size: 13px;
      box-shadow: 0 2px 10px rgba(0, 0, 0, 0.2);
    }

    .web-toolbar-left,
    .web-toolbar-right {
      display: flex;
      align-items: center;
      gap: 10px;
      flex-wrap: wrap;
    }

    .web-toolbar-meta {
      font-family: 'Baskerville', 'Georgia', serif;
      font-size: 14px;
      letter-spacing: 0.02em;
      color: #FAF6EC;
    }

    .web-btn {
      display: inline-block;
      padding: 5px 11px;
      border: 1px solid #C9C0B1;
      border-radius: 2px;
      color: #FAF6EC;
      text-decoration: none;
      font-size: 12px;
      font-weight: 600;
      letter-spacing: 0.03em;
    }

    .web-btn:hover {
      background: #2F2C27;
      text-decoration: none;
    }

    .web-btn-primary {
      background: #8B261D;
      border-color: #8B261D;
      color: #FAF6EC;
    }

    .web-btn-primary:hover {
      background: #A53025;
    }

    .pages-stage {
      width: 100%;
      overflow-x: auto;
      padding: 20px 12px 10px 12px;
    }

    .page {
      margin: 0 auto 24px auto;
      box-shadow: 0 6px 24px rgba(24, 23, 21, 0.22);
      border: 1px solid #C5BCA9;
    }
  }

  @media print {
    .web-toolbar {
      display: none !important;
    }

    .pages-stage {
      padding: 0;
      margin: 0;
      overflow: visible;
    }

    .page {
      margin: 0;
      box-shadow: none;
      border: none;
    }
  }
"""
    raw_html = raw_html.replace("</style>", web_css + "\n</style>", 1)

    toolbar_html = f"""<nav class="web-toolbar" aria-label="Edition controls">
  <div class="web-toolbar-left">
    <a class="web-btn" href="../../">&#8592; All Editions</a>
    <span class="web-toolbar-meta">The Cloud &amp; Architecture Chronicle &bull; {esc(meta["volume_issue"])} &bull; {esc(meta["dateline"])}</span>
  </div>
  <div class="web-toolbar-right">
    <a class="web-btn web-btn-primary" href="{esc(pdf_filename)}" download>Download 4-Page PDF</a>
    <a class="web-btn" href="{esc(SUBSTACK_URL)}" target="_blank" rel="noopener noreferrer">Subscribe by Email</a>
    <a class="web-btn" href="{esc(FEEDBACK_URL)}" target="_blank" rel="noopener noreferrer">Send Feedback</a>
  </div>
</nav>
<div class="pages-stage">
"""
    raw_html = raw_html.replace("<body>", "<body>\n" + toolbar_html, 1)
    raw_html = raw_html.replace("</body>", "</div>\n</body>", 1)
    return raw_html


def render_compact_pdf(html_path: str, pdf_path: str) -> None:
    subprocess.run(
        [
            CHROME_BIN,
            "--headless=new",
            "--disable-gpu",
            "--no-pdf-header-footer",
            f"--print-to-pdf={pdf_path}",
            html_path,
        ],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )


def render_newsstand_index(editions: list[dict]) -> str:
    latest = editions[0]
    older = editions[1:]

    teasers_html = ""
    if latest.get("teasers"):
        items = "".join(f"<li>{esc(t)}</li>" for t in latest["teasers"])
        teasers_html = f'<ul class="hero-teasers">{items}</ul>'

    desk_pill = ""
    if latest.get("learning_track") and latest.get("learning_topic"):
        desk_pill = (
            f'<div class="desk-callout">'
            f'<span class="track-badge">{esc(latest["learning_track"])}</span> '
            f'<strong>5-Minute Learning Desk:</strong> {esc(latest["learning_topic"])}'
            f"</div>"
        )

    thumb_html = ""
    if latest.get("front_thumb"):
        thumb_html = (
            f'<a class="hero-thumb-link" href="{esc(latest["html_path"])}">'
            f'<img src="{esc(latest["front_thumb"])}" alt="Front-page editorial etching for {esc(latest["dateline"])}">'
            f"</a>"
        )

    archive_cards = []
    for ed in editions:
        card_thumb = ""
        if ed.get("front_thumb"):
            card_thumb = (
                f'<a class="card-thumb" href="{esc(ed["html_path"])}">'
                f'<img src="{esc(ed["front_thumb"])}" alt="Front-page etching for {esc(ed["dateline"])}">'
                f"</a>"
            )
        archive_cards.append(
            f"""<article class="archive-card">
          {card_thumb}
          <div class="card-body">
            <div class="kicker">{esc(ed["volume_issue"])} &bull; {esc(ed["dateline"])}</div>
            <h3><a class="headline-link" href="{esc(ed["html_path"])}">{esc(ed["lead_headline"])}</a></h3>
            <p class="card-deck">{esc(ed["lead_deck"])}</p>
            <div class="card-actions">
              <a class="btn-solid" href="{esc(ed["html_path"])}">Read in Browser</a>
              <a class="btn-outline" href="{esc(ed["pdf_path"])}">PDF ({ed["pdf_size_kb"]} KB)</a>
            </div>
          </div>
        </article>"""
        )

    archive_grid_html = "\n        ".join(archive_cards)
    issue_count = len(editions)
    issue_word = "Issue" if issue_count == 1 else "Issues"

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>The Cloud &amp; Architecture Chronicle | Daily Newsprint Broadsheet</title>
<meta name="description" content="A free 4-page classic newsprint broadsheet covering Google Cloud, Google AI, Release Notes, Architecture Musings, and community builder stories. Curated by Romin Irani.">
<meta property="og:type" content="website">
<meta property="og:title" content="The Cloud &amp; Architecture Chronicle | Free 4-Page Daily Cloud &amp; AI Broadsheet">
<meta property="og:description" content="A free 4-page classic newsprint broadsheet covering Google Cloud, Google AI, Release Notes, Architecture Musings, a 5-minute learning desk, and a 9x9 crossword. Curated by Romin Irani.">
<meta property="og:url" content="{esc(SITE_BASE_URL)}/">
<meta property="og:image" content="{esc(SITE_BASE_URL)}/assets/chronicle-hero.jpg">
<meta name="twitter:card" content="summary_large_image">
<meta name="twitter:title" content="The Cloud &amp; Architecture Chronicle | Free 4-Page Daily Cloud &amp; AI Broadsheet">
<meta name="twitter:description" content="A free 4-page classic newsprint broadsheet covering Google Cloud, Google AI, Release Notes, Architecture Musings, and a daily cloud crossword.">
<meta name="twitter:image" content="{esc(SITE_BASE_URL)}/assets/chronicle-hero.jpg">
<link rel="alternate" type="application/rss+xml" title="The Cloud &amp; Architecture Chronicle RSS" href="feed.xml">
<style>
  * {{
    box-sizing: border-box;
  }}

  html, body {{
    margin: 0;
    padding: 0;
    background: #E8E1CF;
    color: #181715;
    font-family: 'Charter', 'Georgia', 'Iowan Old Style', serif;
    line-height: 1.45;
  }}

  a {{
    color: inherit;
    text-decoration: none;
  }}

  .sheet {{
    max-width: 980px;
    margin: 24px auto 40px auto;
    background: #FAF6EC;
    border: 1px solid #C2B8A3;
    box-shadow: 0 8px 28px rgba(24, 23, 21, 0.16);
    padding: 28px 34px 24px 34px;
  }}

  .masthead {{
    display: grid;
    grid-template-columns: 175px 1fr 175px;
    gap: 16px;
    align-items: center;
    border-bottom: 4px double #181715;
    padding-bottom: 14px;
    margin-bottom: 8px;
  }}

  .ear-box {{
    border: 1px solid #181715;
    background: #F1EBE0;
    padding: 8px 10px;
    font-family: 'Helvetica Neue', Arial, sans-serif;
    font-size: 11.5px;
    line-height: 1.38;
  }}

  .ear-title {{
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: 0.06em;
    font-size: 10.5px;
    color: #8B261D;
    border-bottom: 1px solid #B5AC9C;
    padding-bottom: 3px;
    margin-bottom: 5px;
  }}

  .masthead-center {{
    text-align: center;
  }}

  .paper-title {{
    font-family: 'Baskerville', 'Georgia', 'Times New Roman', serif;
    font-size: 36px;
    font-weight: 700;
    line-height: 1.05;
    text-transform: uppercase;
    letter-spacing: 0.015em;
    margin: 0;
  }}

  .paper-sub {{
    font-style: italic;
    font-size: 14px;
    color: #46413B;
    margin-top: 6px;
  }}

  .dateline-bar {{
    display: flex;
    flex-wrap: wrap;
    justify-content: space-between;
    gap: 8px;
    border-top: 1px solid #181715;
    border-bottom: 2px solid #181715;
    padding: 6px 2px;
    margin-bottom: 20px;
    font-family: 'Helvetica Neue', Arial, sans-serif;
    font-size: 11.5px;
    font-weight: 600;
    letter-spacing: 0.055em;
    text-transform: uppercase;
  }}

  .dateline-bar a {{
    color: #1F4B6E;
  }}

  .dateline-bar a:hover {{
    text-decoration: underline;
  }}

  .kicker {{
    font-family: 'Helvetica Neue', Arial, sans-serif;
    font-size: 11px;
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: 0.065em;
    color: #8B261D;
    margin-bottom: 5px;
  }}

  .sec-banner {{
    font-family: 'Baskerville', 'Georgia', serif;
    font-size: 17px;
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: 0.04em;
    border-top: 2px solid #181715;
    border-bottom: 1px solid #181715;
    padding: 5px 0;
    margin: 24px 0 14px 0;
  }}

  /* Latest Edition Hero */
  .hero {{
    display: grid;
    grid-template-columns: 1.15fr 1fr;
    gap: 22px;
    align-items: start;
    background: #F4EFE3;
    border: 2px solid #181715;
    padding: 18px 20px;
  }}

  .hero-headline {{
    font-family: 'Baskerville', 'Georgia', serif;
    font-size: 26px;
    font-weight: 700;
    line-height: 1.12;
    margin: 0 0 8px 0;
  }}

  .headline-link {{
    border-bottom: 1px dotted #8C8272;
  }}

  .headline-link:hover {{
    border-bottom-color: #181715;
  }}

  .hero-deck {{
    font-style: italic;
    font-size: 15px;
    color: #3D3832;
    margin: 0 0 12px 0;
  }}

  .hero-teasers {{
    margin: 0 0 12px 0;
    padding-left: 18px;
    font-size: 13.5px;
    color: #2E2A25;
  }}

  .hero-teasers li {{
    margin-bottom: 5px;
  }}

  .desk-callout {{
    background: #FAF6EC;
    border: 1px solid #B5AC9C;
    padding: 7px 10px;
    font-size: 13px;
    margin-bottom: 14px;
  }}

  .track-badge {{
    display: inline-block;
    font-family: 'Helvetica Neue', Arial, sans-serif;
    font-size: 10px;
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: 0.06em;
    background: #8B261D;
    color: #FAF6EC;
    padding: 2px 6px;
    border-radius: 2px;
    vertical-align: middle;
    margin-right: 4px;
  }}

  .hero-actions,
  .card-actions {{
    display: flex;
    flex-wrap: wrap;
    gap: 10px;
    font-family: 'Helvetica Neue', Arial, sans-serif;
  }}

  .btn-solid {{
    display: inline-block;
    background: #181715;
    color: #FAF6EC;
    padding: 8px 14px;
    font-size: 13px;
    font-weight: 700;
    letter-spacing: 0.03em;
    border: 1.5px solid #181715;
    border-radius: 2px;
  }}

  .btn-solid:hover {{
    background: #8B261D;
    border-color: #8B261D;
  }}

  .btn-outline {{
    display: inline-block;
    background: #FAF6EC;
    color: #181715;
    padding: 8px 14px;
    font-size: 13px;
    font-weight: 700;
    letter-spacing: 0.03em;
    border: 1.5px solid #181715;
    border-radius: 2px;
  }}

  .btn-outline:hover {{
    background: #EFE8D8;
  }}

  .hero-thumb-link {{
    display: block;
    border: 1px solid #181715;
    background: #FAF6EC;
    padding: 6px;
  }}

  .hero-thumb-link img {{
    width: 100%;
    height: auto;
    display: block;
    mix-blend-mode: multiply;
  }}

  /* Archive Grid */
  .archive-grid {{
    display: grid;
    grid-template-columns: repeat(2, 1fr);
    gap: 16px;
  }}

  .archive-card {{
    border: 1px solid #181715;
    background: #F6F1E5;
    display: flex;
    flex-direction: column;
  }}

  .card-thumb {{
    display: block;
    border-bottom: 1px solid #C2B8A3;
    background: #FAF6EC;
    padding: 6px;
  }}

  .card-thumb img {{
    width: 100%;
    height: 170px;
    object-fit: cover;
    display: block;
    mix-blend-mode: multiply;
  }}

  .card-body {{
    padding: 12px 14px 14px 14px;
    display: flex;
    flex-direction: column;
    flex: 1;
  }}

  .card-body h3 {{
    font-family: 'Baskerville', 'Georgia', serif;
    font-size: 18px;
    font-weight: 700;
    line-height: 1.18;
    margin: 0 0 6px 0;
  }}

  .card-deck {{
    font-size: 13.5px;
    color: #3D3832;
    margin: 0 0 12px 0;
    flex: 1;
  }}

  .card-actions .btn-solid,
  .card-actions .btn-outline {{
    padding: 6px 11px;
    font-size: 12px;
  }}

  /* Reader Feedback Strip */
  .feedback-strip {{
    margin-top: 24px;
    border: 2px solid #181715;
    outline: 1px solid #181715;
    outline-offset: -5px;
    background: #F1EBE0;
    padding: 14px 18px;
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 16px;
    flex-wrap: wrap;
  }}

  .feedback-strip-left {{
    max-width: 640px;
  }}

  .feedback-strip h3 {{
    font-family: 'Baskerville', 'Georgia', serif;
    font-size: 17px;
    margin: 0 0 4px 0;
  }}

  .feedback-strip p {{
    margin: 0;
    font-size: 13.5px;
    color: #2E2A25;
  }}

  .feedback-qr {{
    background: #FFFFFF;
    border: 1px solid #181715;
    padding: 4px;
  }}

  .feedback-qr img {{
    width: 78px;
    height: 78px;
    display: block;
    image-rendering: pixelated;
  }}

  .site-footer {{
    margin-top: 20px;
    border-top: 1.5px solid #181715;
    padding-top: 10px;
    display: flex;
    flex-wrap: wrap;
    justify-content: space-between;
    gap: 8px;
    font-family: 'Helvetica Neue', Arial, sans-serif;
    font-size: 12px;
    color: #534D45;
  }}

  .site-footer a {{
    color: #1F4B6E;
    font-weight: 600;
  }}

  @media (max-width: 780px) {{
    .sheet {{
      margin: 0;
      padding: 18px 16px;
      border: none;
    }}

    .masthead {{
      grid-template-columns: 1fr;
    }}

    .ear-box {{
      display: none;
    }}

    .paper-title {{
      font-size: 26px;
    }}

    .hero {{
      grid-template-columns: 1fr;
    }}

    .archive-grid {{
      grid-template-columns: 1fr;
    }}
  }}
</style>
</head>
<body>
  <div class="sheet">
    <header class="masthead">
      <div class="ear-box">
        <div class="ear-title">Edition Desk</div>
        <strong>{issue_count} Published {issue_word}</strong><br>
        4-Page Broadsheet<br>
        HTML + Clickable PDF<br>
        Published Weekdays
      </div>
      <div class="masthead-center">
        <h1 class="paper-title">The Cloud &amp; Architecture Chronicle</h1>
        <div class="paper-sub">Google Cloud News, Release Notes, Architecture Musings &amp; Community Builder Stories</div>
      </div>
      <div class="ear-box">
        <div class="ear-title">Curator &amp; Feed</div>
        Curated by <strong>Romin Irani</strong><br>
        14 Live Cloud Feeds<br>
        <a href="{esc(SUBSTACK_URL)}" target="_blank" rel="noopener noreferrer" style="color:#8B261D;font-weight:700;">Subscribe by Email &#8599;</a><br>
        <a href="feed.xml" style="color:#1F4B6E;font-weight:700;">Subscribe via RSS &#8599;</a><br>
        <a href="latest/" style="color:#1F4B6E;font-weight:700;">Latest Issue Link &#8599;</a>
      </div>
    </header>

    <div class="dateline-bar">
      <span>Latest Edition: {esc(latest["dateline"])}</span>
      <span>100% Attributable &amp; Clickable Links</span>
      <span><a href="{esc(FEEDBACK_URL)}" target="_blank" rel="noopener noreferrer">Tell the Editor &#8599;</a></span>
    </div>

    <section class="hero" aria-label="Latest edition">
      <div>
        <div class="kicker">Latest Issue &bull; {esc(latest["volume_issue"])} &bull; {esc(latest["dateline"])}</div>
        <h2 class="hero-headline">
          <a class="headline-link" href="{esc(latest["html_path"])}">{esc(latest["lead_headline"])}</a>
        </h2>
        <p class="hero-deck">{esc(latest["lead_deck"])}</p>
        {teasers_html}
        {desk_pill}
        <div class="hero-actions">
          <a class="btn-solid" href="{esc(latest["html_path"])}">Read Today's Paper (Browser)</a>
          <a class="btn-outline" href="{esc(latest["pdf_path"])}">Download 4-Page PDF ({latest["pdf_size_kb"]} KB)</a>
          <a class="btn-outline" href="{esc(SUBSTACK_URL)}" target="_blank" rel="noopener noreferrer">Subscribe by Email (Substack)</a>
        </div>
      </div>
      <div>
        {thumb_html}
      </div>
    </section>

    <h2 class="sec-banner">Newsstand Archive ({issue_count} {issue_word})</h2>
    <section class="archive-grid" aria-label="All published editions">
      {archive_grid_html}
    </section>

    <aside class="feedback-strip">
      <div class="feedback-strip-left">
        <div class="kicker">Tell The Editor</div>
        <h3>Suggest a Cloud Topic, Architecture Tip, or Correction</h3>
        <p>Every issue blends 14 official Google Cloud, Google AI, Kubernetes, CNCF, Dev.to, Medium, and architecture feeds into a 4-page daily read. Scan the QR code or tap <a href="{esc(FEEDBACK_URL)}" target="_blank" rel="noopener noreferrer" style="color:#1F4B6E;font-weight:700;border-bottom:1px dotted #1F4B6E;">forms.gle/AYmdmG2pJhnoFja46 &#8599;</a> to share feedback.</p>
      </div>
      <a class="feedback-qr" href="{esc(FEEDBACK_URL)}" target="_blank" rel="noopener noreferrer">
        <img src="assets/feedback-qr.png" alt="QR code for reader feedback form">
      </a>
    </aside>

    <footer class="site-footer">
      <span>The Cloud &amp; Architecture Chronicle &bull; Curated by Romin Irani</span>
      <span>
        <a href="{esc(SUBSTACK_URL)}" target="_blank" rel="noopener noreferrer">Subscribe by Email</a> &bull;
        <a href="latest/">Latest Issue</a> &bull;
        <a href="feed.xml">RSS Feed</a> &bull;
        <a href="https://github.com/rominirani/cloud-architecture-chronicle" target="_blank" rel="noopener noreferrer">GitHub Repo</a>
      </span>
    </footer>
  </div>
</body>
</html>
"""


def render_latest_redirect(latest: dict) -> str:
    target = f'../{latest["html_path"]}'
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta http-equiv="refresh" content="0; url={esc(target)}">
<title>Latest Edition | The Cloud &amp; Architecture Chronicle</title>
</head>
<body style="font-family: Georgia, serif; background: #FAF6EC; color: #181715; padding: 32px;">
  <p>Opening the latest edition ({esc(latest["volume_issue"])}, {esc(latest["dateline"])}): <a href="{esc(target)}">{esc(latest["lead_headline"])}</a></p>
</body>
</html>
"""


def render_rss_feed(editions: list[dict]) -> str:
    now_rfc = email.utils.format_datetime(dt.datetime.now(dt.timezone.utc))
    items_xml = []
    for ed in editions:
        pub_dt = dt.datetime.fromisoformat(ed["date"] + "T09:30:00+00:00")
        pub_rfc = email.utils.format_datetime(pub_dt)
        link = f'{SITE_BASE_URL}/{ed["html_path"]}'
        pdf_link = f'{SITE_BASE_URL}/{ed["pdf_path"]}'
        desc = f'{ed["lead_deck"]} Read in browser or download the 4-page PDF at {pdf_link}.'
        items_xml.append(
            f"""    <item>
      <title>{esc(ed["volume_issue"])}: {esc(ed["lead_headline"])} ({esc(ed["date"])})</title>
      <link>{esc(link)}</link>
      <guid isPermaLink="true">{esc(link)}</guid>
      <pubDate>{esc(pub_rfc)}</pubDate>
      <description>{esc(desc)}</description>
    </item>"""
        )

    joined = "\n".join(items_xml)
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0">
  <channel>
    <title>The Cloud &amp; Architecture Chronicle</title>
    <link>{esc(SITE_BASE_URL)}/</link>
    <description>A 4-page classic newsprint broadsheet covering Google Cloud, Google AI, Release Notes, Architecture Musings, and community builder stories. Curated by Romin Irani.</description>
    <language>en-us</language>
    <lastBuildDate>{esc(now_rfc)}</lastBuildDate>
{joined}
  </channel>
</rss>
"""


def extract_social_highlights(edition_date: str) -> list[str]:
    social_path = os.path.join(BASE_DIR, "data", f"social-{edition_date}.md")
    if not os.path.isfile(social_path):
        return []
    with open(social_path, encoding="utf-8") as f:
        text = f.read()

    match = re.search(r"## LinkedIn Post.*?```(?:text)?\s*\n(.*?)```", text, re.S)
    if not match:
        return []

    highlights: list[str] = []
    for raw_line in match.group(1).splitlines():
        line = raw_line.strip()
        if re.match(r"^- Page [1-4]\b", line):
            highlights.append(line[2:].strip())
    return highlights


def build_substack_bullets(meta: dict, highlights: list[str]) -> list[str]:
    if highlights:
        bullets = list(highlights)
    else:
        bullets = list(meta.get("teasers") or [])

    track = (meta.get("learning_track") or "").strip()
    topic = (meta.get("learning_topic") or "").strip()
    if track and topic:
        joined = " ".join(bullets).lower()
        if topic.lower() not in joined:
            bullets.append(f"5-Minute Learning Desk ({track}): {topic}")
    return bullets


def render_substack_markdown(meta: dict, highlights: list[str]) -> str:
    vol_issue = meta["volume_issue"]
    headline = meta["lead_headline"]
    deck = meta["lead_deck"]
    date_str = meta["date"]
    dateline = meta["dateline"]

    web_url = f'{SITE_BASE_URL}/{meta["html_path"]}'
    pdf_url = f'{SITE_BASE_URL}/{meta["pdf_path"]}'
    front_thumb = meta.get("front_thumb") or ""
    front_img_url = f"{SITE_BASE_URL}/{front_thumb}" if front_thumb else ""

    title_line = f"{vol_issue}: {headline}"
    bullets = build_substack_bullets(meta, highlights)
    bullet_lines = "\n".join(f"- {b}" for b in bullets)
    img_md = f"![Front-page illustration for {dateline}]({front_img_url})\n\n" if front_img_url else ""

    return f"""# Substack Email Draft: {title_line} ({date_str})

- **Substack Section:** The Cloud & Architecture Chronicle ({SUBSTACK_URL})
- **Post Title:** `{title_line}`
- **Subtitle:** `{deck}`
- **Front-Page Image URL:** `{front_img_url or "N/A"}`

---

{img_md}{deck}

This weekday 4-page newsprint broadsheet brings together 14 live Google Cloud, Google AI, Release Notes, Kubernetes, CNCF, Medium, and architecture feeds in one printable, clickable issue.

- **Read Today's 4-Page Web Edition:** {web_url}
- **Download 4-Page Printable PDF ({meta["pdf_size_kb"]} KB):** {pdf_url}

### Inside Today's 4 Pages

{bullet_lines}

---

- Browse all back issues on the Newsstand: {SITE_BASE_URL}/
- Suggest a topic or share feedback: {FEEDBACK_URL}
"""


def render_substack_html(meta: dict, highlights: list[str]) -> str:
    vol_issue = meta["volume_issue"]
    headline = meta["lead_headline"]
    deck = meta["lead_deck"]
    dateline = meta["dateline"]
    date_str = meta["date"]

    web_url = f'{SITE_BASE_URL}/{meta["html_path"]}'
    pdf_url = f'{SITE_BASE_URL}/{meta["pdf_path"]}'
    front_thumb = meta.get("front_thumb") or ""
    front_img_url = f"{SITE_BASE_URL}/{front_thumb}" if front_thumb else ""

    title_line = f"{vol_issue}: {headline}"
    bullets = build_substack_bullets(meta, highlights)
    bullets_html = "\n      ".join(f"<li>{esc(b)}</li>" for b in bullets)

    img_block = ""
    if front_img_url:
        img_block = (
            f'    <p style="margin:0 0 16px 0;">\n'
            f'      <a href="{esc(web_url)}">\n'
            f'        <img src="{esc(front_img_url)}" alt="Front-page etching for {esc(dateline)}" '
            f'style="width:100%;max-width:640px;height:auto;border:1px solid #181715;display:block;">\n'
            f'      </a>\n'
            f'    </p>\n'
        )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Substack Draft | {esc(title_line)} ({esc(date_str)})</title>
<style>
  body {{
    margin: 0;
    padding: 0;
    background: #F4EFE3;
    color: #181715;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
    line-height: 1.55;
  }}
  .helper-bar {{
    position: sticky;
    top: 0;
    z-index: 10;
    background: #181715;
    color: #FAF6EC;
    padding: 14px 20px;
    border-bottom: 3px solid #8B261D;
  }}
  .helper-row {{
    max-width: 720px;
    margin: 0 auto;
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
  }}
  .helper-meta {{
    font-size: 13px;
    color: #E8E1CF;
  }}
  .helper-meta strong {{
    color: #FFFFFF;
  }}
  .helper-actions {{
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
  }}
  button.copy-btn {{
    background: #8B261D;
    color: #FAF6EC;
    border: 1px solid #FAF6EC;
    border-radius: 4px;
    padding: 8px 14px;
    font-size: 13px;
    font-weight: 700;
    cursor: pointer;
  }}
  button.copy-btn.secondary {{
    background: #2F2C27;
  }}
  button.copy-btn:hover {{
    opacity: 0.92;
  }}
  .draft-wrap {{
    max-width: 680px;
    margin: 24px auto 48px auto;
    background: #FFFFFF;
    border: 1px solid #C9C0B1;
    border-radius: 4px;
    padding: 28px 32px;
  }}
  .field-box {{
    background: #FAF6EC;
    border: 1px solid #C9C0B1;
    padding: 12px 14px;
    margin-bottom: 20px;
    font-size: 14px;
  }}
  .field-box div {{
    margin-bottom: 6px;
  }}
  .field-box div:last-child {{
    margin-bottom: 0;
  }}
  #substack-body {{
    font-family: Charter, Georgia, serif;
    font-size: 17px;
    color: #181715;
  }}
  #substack-body h3 {{
    font-family: Baskerville, Georgia, serif;
    font-size: 20px;
    margin: 22px 0 10px 0;
  }}
  #substack-body ul {{
    padding-left: 20px;
    margin: 0 0 18px 0;
  }}
  #substack-body li {{
    margin-bottom: 8px;
  }}
</style>
</head>
<body>
  <div class="helper-bar">
    <div class="helper-row">
      <div class="helper-meta">
        Section: <strong>The Cloud &amp; Architecture Chronicle</strong> &bull; {esc(dateline)}
      </div>
      <div class="helper-actions">
        <button type="button" class="copy-btn secondary" id="copy-title-btn">Copy Title</button>
        <button type="button" class="copy-btn secondary" id="copy-subtitle-btn">Copy Subtitle</button>
        <button type="button" class="copy-btn" id="copy-body-btn">Copy Email Body for Substack</button>
      </div>
    </div>
  </div>

  <main class="draft-wrap">
    <div class="field-box">
      <div><strong>Post Title:</strong> <span id="post-title">{esc(title_line)}</span></div>
      <div><strong>Subtitle:</strong> <span id="post-subtitle">{esc(deck)}</span></div>
      <div><strong>Publish Section URL:</strong> <a href="{esc(SUBSTACK_URL)}" target="_blank" rel="noopener noreferrer">{esc(SUBSTACK_URL)}</a></div>
    </div>

    <article id="substack-body">
{img_block}      <p style="margin:0 0 14px 0;">{esc(deck)}</p>
      <p style="margin:0 0 18px 0;">This weekday 4-page newsprint broadsheet brings together 14 live Google Cloud, Google AI, Release Notes, Kubernetes, CNCF, Medium, and architecture feeds in one printable, clickable issue.</p>
      <p style="margin:0 0 10px 0;">
        <strong><a href="{esc(web_url)}" style="color:#8B261D;">Read Today's 4-Page Web Edition &rarr;</a></strong>
      </p>
      <p style="margin:0 0 20px 0;">
        <strong><a href="{esc(pdf_url)}" style="color:#1F4B6E;">Download 4-Page Printable PDF ({meta["pdf_size_kb"]} KB) &rarr;</a></strong>
      </p>
      <h3>Inside Today's 4 Pages</h3>
      <ul>
      {bullets_html}
      </ul>
      <hr style="border:none;border-top:1px solid #D8D0C0;margin:20px 0;">
      <p style="font-size:15px;color:#46413B;margin:0;">
        Browse all back issues on the <a href="{esc(SITE_BASE_URL)}/" style="color:#1F4B6E;">Chronicle Newsstand</a> or
        <a href="{esc(FEEDBACK_URL)}" style="color:#1F4B6E;">share topic suggestions and feedback</a>.
      </p>
    </article>
  </main>

  <script>
    (function () {{
      function flashLabel(btn, doneText) {{
        var orig = btn.textContent;
        btn.textContent = doneText;
        window.setTimeout(function () {{
          btn.textContent = orig;
        }}, 1800);
      }}

      function copyPlain(text, btn) {{
        if (navigator.clipboard && navigator.clipboard.writeText) {{
          navigator.clipboard.writeText(text).then(function () {{
            flashLabel(btn, "Copied");
          }});
          return;
        }}
        var ta = document.createElement("textarea");
        ta.value = text;
        document.body.appendChild(ta);
        ta.select();
        document.execCommand("copy");
        document.body.removeChild(ta);
        flashLabel(btn, "Copied");
      }}

      document.getElementById("copy-title-btn").addEventListener("click", function () {{
        copyPlain(document.getElementById("post-title").textContent, this);
      }});

      document.getElementById("copy-subtitle-btn").addEventListener("click", function () {{
        copyPlain(document.getElementById("post-subtitle").textContent, this);
      }});

      document.getElementById("copy-body-btn").addEventListener("click", function () {{
        var btn = this;
        var bodyEl = document.getElementById("substack-body");
        if (navigator.clipboard && window.ClipboardItem) {{
          var htmlBlob = new Blob([bodyEl.outerHTML], {{ type: "text/html" }});
          var textBlob = new Blob([bodyEl.innerText], {{ type: "text/plain" }});
          navigator.clipboard.write([
            new ClipboardItem({{ "text/html": htmlBlob, "text/plain": textBlob }})
          ]).then(function () {{
            flashLabel(btn, "Email Body Copied");
          }}).catch(function () {{
            selectAndCopy(bodyEl, btn);
          }});
        }} else {{
          selectAndCopy(bodyEl, btn);
        }}
      }});

      function selectAndCopy(el, btn) {{
        var range = document.createRange();
        range.selectNodeContents(el);
        var sel = window.getSelection();
        sel.removeAllRanges();
        sel.addRange(range);
        document.execCommand("copy");
        sel.removeAllRanges();
        flashLabel(btn, "Email Body Copied");
      }}
    }})();
  </script>
</body>
</html>
"""


def write_substack_drafts(meta: dict) -> tuple[str, str]:
    date_str = meta["date"]
    data_dir = os.path.join(BASE_DIR, "data")
    os.makedirs(data_dir, exist_ok=True)
    highlights = extract_social_highlights(date_str)

    md_path = os.path.join(data_dir, f"substack-{date_str}.md")
    with open(md_path, "w", encoding="utf-8") as f:
        f.write(render_substack_markdown(meta, highlights))

    html_path = os.path.join(data_dir, f"substack-{date_str}.html")
    with open(html_path, "w", encoding="utf-8") as f:
        f.write(render_substack_html(meta, highlights))

    print(f"Substack draft (Markdown): {md_path}")
    print(f"Substack draft (1-click copy HTML): {html_path}")
    return md_path, html_path


def inject_subscribe_toolbar_btn(edition_date: str) -> bool:
    ed_html_path = os.path.join(DOCS_DIR, "editions", edition_date, "index.html")
    if not os.path.isfile(ed_html_path):
        return False
    with open(ed_html_path, encoding="utf-8") as f:
        content = f.read()
    if SUBSTACK_URL in content:
        return False

    feedback_btn = f'<a class="web-btn" href="{esc(FEEDBACK_URL)}" target="_blank" rel="noopener noreferrer">Send Feedback</a>'
    subscribe_btn = f'<a class="web-btn" href="{esc(SUBSTACK_URL)}" target="_blank" rel="noopener noreferrer">Subscribe by Email</a>'
    if feedback_btn not in content:
        return False

    updated = content.replace(feedback_btn, f"{subscribe_btn}\n    {feedback_btn}", 1)
    with open(ed_html_path, "w", encoding="utf-8") as f:
        f.write(updated)
    return True


def write_newsstand_files(editions: list[dict]) -> None:
    if not editions:
        raise ValueError("No editions found in docs/editions.json")

    with open(os.path.join(DOCS_DIR, "index.html"), "w", encoding="utf-8") as f:
        f.write(render_newsstand_index(editions))

    latest_dir = os.path.join(DOCS_DIR, "latest")
    os.makedirs(latest_dir, exist_ok=True)
    with open(os.path.join(latest_dir, "index.html"), "w", encoding="utf-8") as f:
        f.write(render_latest_redirect(editions[0]))

    with open(os.path.join(DOCS_DIR, "feed.xml"), "w", encoding="utf-8") as f:
        f.write(render_rss_feed(editions))

    nojekyll_path = os.path.join(DOCS_DIR, ".nojekyll")
    if not os.path.exists(nojekyll_path):
        with open(nojekyll_path, "w", encoding="utf-8") as f:
            f.write("")


def refresh_site_and_drafts() -> dict | None:
    index_json_path = os.path.join(DOCS_DIR, "editions.json")
    if not os.path.isfile(index_json_path):
        raise FileNotFoundError(f"Missing {index_json_path}")

    with open(index_json_path, encoding="utf-8") as f:
        editions: list[dict] = json.load(f)

    editions.sort(key=lambda e: e["date"], reverse=True)
    write_newsstand_files(editions)

    patched_count = 0
    for ed in editions:
        if inject_subscribe_toolbar_btn(ed["date"]):
            patched_count += 1
        write_substack_drafts(ed)

    print(f"Refreshed newsstand ({len(editions)} editions), patched {patched_count} edition toolbars.")
    return editions[0] if editions else None


def publish_edition(edition_date: str, html_arg: str | None) -> dict:
    if not DATE_RE.match(edition_date):
        raise ValueError(f"Invalid --date format: {edition_date!r} (expected YYYY-MM-DD)")

    if html_arg:
        src_html = safe_resolve_inside_base(html_arg)
    else:
        v2_candidate = os.path.join(BASE_DIR, f"edition-{edition_date}-v2.html")
        v1_candidate = os.path.join(BASE_DIR, f"edition-{edition_date}.html")
        src_html = v2_candidate if os.path.exists(v2_candidate) else v1_candidate
        src_html = safe_resolve_inside_base(src_html)

    if not os.path.isfile(src_html):
        raise FileNotFoundError(f"Edition HTML not found: {src_html}")

    with open(src_html, encoding="utf-8") as f:
        raw_html = f.read()

    meta = extract_metadata(edition_date, raw_html)

    # Ensure shared docs/assets/feedback-qr.png and chronicle-hero.jpg exist
    shared_assets = os.path.join(DOCS_DIR, "assets")
    os.makedirs(shared_assets, exist_ok=True)
    src_qr = os.path.join(BASE_DIR, "assets", "feedback-qr.png")
    if os.path.isfile(src_qr):
        shutil.copy2(src_qr, os.path.join(shared_assets, "feedback-qr.png"))
    src_hero = os.path.join(BASE_DIR, "assets", "chronicle-hero-16x9.png")
    if os.path.isfile(src_hero):
        compress_image_to_jpg(src_hero, os.path.join(shared_assets, "chronicle-hero.jpg"))

    ed_dir = os.path.join(DOCS_DIR, "editions", edition_date)
    ed_assets_dir = os.path.join(ed_dir, "assets")
    os.makedirs(ed_assets_dir, exist_ok=True)

    # Compress artwork and rewrite image paths
    img_srcs = sorted(set(re.findall(r'<img[^>]+src="([^"]+)"', raw_html)))
    rewritten_html = raw_html
    front_thumb_rel = ""

    for src in img_srcs:
        if src.startswith("http://") or src.startswith("https://") or src.startswith("data:"):
            continue
        base_name = os.path.basename(src)
        local_img = safe_resolve_inside_base(src)
        if not os.path.isfile(local_img):
            raise FileNotFoundError(f"Referenced image not found: {local_img}")

        if base_name == "feedback-qr.png":
            rewritten_html = rewritten_html.replace(f'src="{src}"', 'src="../../assets/feedback-qr.png"')
        else:
            stem = os.path.splitext(base_name)[0]
            out_jpg_name = f"{stem}.jpg"
            out_jpg_path = os.path.join(ed_assets_dir, out_jpg_name)
            compress_image_to_jpg(local_img, out_jpg_path)
            rewritten_html = rewritten_html.replace(f'src="{src}"', f'src="assets/{out_jpg_name}"')
            if "frontpage" in stem.lower() and not front_thumb_rel:
                front_thumb_rel = f"editions/{edition_date}/assets/{out_jpg_name}"

    pdf_filename = f"cloud-architecture-chronicle-{edition_date}.pdf"
    web_html = build_web_reader_html(rewritten_html, meta, pdf_filename)

    out_html_path = os.path.join(ed_dir, "index.html")
    with open(out_html_path, "w", encoding="utf-8") as f:
        f.write(web_html)

    out_pdf_path = os.path.join(ed_dir, pdf_filename)
    render_compact_pdf(out_html_path, out_pdf_path)

    pdf_size_kb = max(1, round(os.path.getsize(out_pdf_path) / 1024))
    meta["front_thumb"] = front_thumb_rel
    meta["html_path"] = f"editions/{edition_date}/"
    meta["pdf_path"] = f"editions/{edition_date}/{pdf_filename}"
    meta["pdf_size_kb"] = pdf_size_kb

    # Load and update docs/editions.json
    index_json_path = os.path.join(DOCS_DIR, "editions.json")
    editions: list[dict] = []
    if os.path.isfile(index_json_path):
        with open(index_json_path, encoding="utf-8") as f:
            editions = json.load(f)

    editions = [e for e in editions if e.get("date") != edition_date]
    editions.append(meta)
    editions.sort(key=lambda e: e["date"], reverse=True)

    with open(index_json_path, "w", encoding="utf-8") as f:
        json.dump(editions, f, indent=2, ensure_ascii=False)
        f.write("\n")

    write_newsstand_files(editions)
    write_substack_drafts(meta)

    print(f"Published {edition_date} ({meta['volume_issue']}): {out_html_path}")
    print(f"Compact PDF: {out_pdf_path} ({pdf_size_kb} KB)")
    print(f"Updated newsstand ({len(editions)} editions): {os.path.join(DOCS_DIR, 'index.html')}")
    return meta


def git_commit_and_push(meta: dict | None, commit_msg: str | None = None) -> None:
    subprocess.run(
        [GIT_BIN, "-C", BASE_DIR, "add", "docs", "scripts/publish_edition.py", "README.md", ".gitignore"],
        check=True,
    )
    status = subprocess.run(
        [GIT_BIN, "-C", BASE_DIR, "diff", "--cached", "--quiet"],
    )
    if status.returncode == 0:
        print("No new GitHub Pages changes to commit.")
        return

    if commit_msg:
        msg = commit_msg
    elif meta:
        msg = f"Publish {meta['volume_issue']} ({meta['date']}): {meta['lead_headline']}"
    else:
        msg = "Update Chronicle GitHub Pages newsstand"

    subprocess.run([GIT_BIN, "-C", BASE_DIR, "commit", "-m", msg], check=True)
    subprocess.run([GIT_BIN, "-C", BASE_DIR, "push", "origin", "main"], check=True)
    target_path = meta["html_path"] if meta else ""
    print(f"Pushed to GitHub Pages: {SITE_BASE_URL}/{target_path}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Publish a Chronicle edition to GitHub Pages (/docs).")
    parser.add_argument("--date", default=None, help="Edition date in YYYY-MM-DD format")
    parser.add_argument("--html", default=None, help="Optional explicit source HTML filename")
    parser.add_argument("--push", action="store_true", help="Commit and push /docs to origin main")
    parser.add_argument(
        "--substack-only",
        action="store_true",
        help="Generate only data/substack-YYYY-MM-DD.{md,html} from docs/editions.json",
    )
    parser.add_argument(
        "--refresh-site",
        action="store_true",
        help="Regenerate newsstand index, inject Subscribe links on existing editions, and build all Substack drafts",
    )
    args = parser.parse_args()

    if args.refresh_site:
        latest = refresh_site_and_drafts()
        if args.push:
            git_commit_and_push(latest, commit_msg="Add Substack email subscribe links and draft generator")
        return

    if not args.date:
        parser.error("--date YYYY-MM-DD is required unless --refresh-site is passed")

    if args.substack_only:
        index_json_path = os.path.join(DOCS_DIR, "editions.json")
        with open(index_json_path, encoding="utf-8") as f:
            editions = json.load(f)
        match = next((e for e in editions if e.get("date") == args.date), None)
        if not match:
            raise FileNotFoundError(f"Edition {args.date} not found in {index_json_path}")
        write_substack_drafts(match)
        return

    meta = publish_edition(args.date, args.html)
    if args.push:
        git_commit_and_push(meta)


if __name__ == "__main__":
    main()
