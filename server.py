#!/usr/bin/env python3
"""
Tiny server for ebpf_papers. Anyone can read the catalog, and POST /api/save persists papers.json to disk.

Only the files listed in PUBLIC_FILES are served, so .git and this script can't be downloaded.
With TRUST_LOGIN_PROXY=1, every request reaching /api/ has already passed the site's login check in Nginx,
so this must then listen only on 127.0.0.1. Without it, the catalog is read-only.
"""

import html
import json
import os
import sys
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import quote, unquote

APP_DIR = os.path.dirname(os.path.abspath(__file__))
PAPERS_FILE = os.environ.get("PAPERS_FILE") or os.path.join(APP_DIR, "papers.json")
HOST = os.environ.get("HOST", "0.0.0.0")
LOGIN_CHECKED = os.environ.get("TRUST_LOGIN_PROXY") == "1"
SITE_ORIGIN = os.environ.get("CATALOG_ORIGIN", "")
MAX_SAVE_BYTES = 10 * 1024 * 1024
PUBLIC_FILES = {"/": "index.html", "/index.html": "index.html", "/style.css": "style.css",
                "/script.js": "script.js", "/favicon.svg": "favicon.svg"}


# --------------- Pages for search engines ---------------
# The main page builds its list with JavaScript and shows ten papers at a time, so each paper
# also gets a plain page here that search engines can read. They're built from the live
# papers.json on every request, so edits appear straight away.

PUBLIC_URL = SITE_ORIGIN or "https://ebpf.sutwalprince.in"
SITE_NAME = "eBPF Papers"
STYLE_VERSION = "8"


def load_papers():
    with open(PAPERS_FILE, encoding="utf-8") as f:
        return json.load(f)


def paper_title(paper):
    return str(paper.get("title") or paper.get("paper_title") or "Untitled")


def paper_authors(paper):
    authors = paper.get("authors") or []
    return [str(a) for a in authors] if isinstance(authors, list) else [str(authors)]


def paper_path(paper):
    return "/paper/" + quote(str(paper.get("id", "")), safe="")


def web_link(value):
    """Only web links are published, never javascript: or data: addresses."""
    return value if isinstance(value, str) and value.lower().startswith(("http://", "https://")) else ""


def venue_label(paper):
    return " ".join(str(part) for part in (paper.get("venue"), paper.get("year")) if part)


def short_text(text, limit=155):
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[:limit - 1].rsplit(" ", 1)[0] + "\u2026"


def page_html(title, description, path, body, structured_data, og_type="website"):
    e = html.escape
    url = PUBLIC_URL + path
    # "<" is escaped so that text in the data can never close this script block.
    data = json.dumps(structured_data, ensure_ascii=False).replace("<", "\\u003c")
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>{e(title)}</title>
<meta name="description" content="{e(description)}">
<link rel="canonical" href="{e(url)}">
<meta property="og:site_name" content="{SITE_NAME}">
<meta property="og:type" content="{og_type}">
<meta property="og:title" content="{e(title)}">
<meta property="og:description" content="{e(description)}">
<meta property="og:url" content="{e(url)}">
<link rel="icon" href="/favicon.svg" type="image/svg+xml">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link href="https://fonts.googleapis.com/css2?family=JetBrains+Mono:wght@400;500;600;800&family=IBM+Plex+Sans:wght@400;500;600&display=swap" rel="stylesheet">
<link rel="stylesheet" href="/style.css?v={STYLE_VERSION}">
<script type="application/ld+json">{data}</script>
</head>
<body>
<header class="site-header">
  <div class="wrap header-inner">
    <a class="site-home" href="https://sutwalprince.in/">devprince</a>
    <div class="brand"><span class="brand-mark">$</span><a class="brand-link" href="/">ebpf_papers</a></div>
  </div>
</header>
<main class="wrap static-page">
{body}
</main>
</body>
</html>
""".encode()


def paper_page(paper):
    e = html.escape
    title = paper_title(paper)
    summary = str(paper.get("summary") or "")
    authors = paper_authors(paper)
    venue = venue_label(paper)
    path = paper_path(paper)
    links = paper.get("links") if isinstance(paper.get("links"), dict) else {}
    link_html = "".join(
        f'<a href="{e(url)}" rel="noopener">{label} &#8599;</a>'
        for label, url in (("paper", web_link(links.get("paper"))), ("code", web_link(links.get("code"))), ("talk", web_link(links.get("talk"))))
        if url
    )
    categories = paper.get("categories") if isinstance(paper.get("categories"), list) else []
    body = f"""<article class="paper-card static-paper">
  <h1 class="card-title">{e(title)}</h1>
  {f'<p class="card-authors">{e(", ".join(authors))}</p>' if authors else ""}
  {f'<p class="static-venue">{e(venue)}</p>' if venue else ""}
  {f'<p class="card-summary">{e(summary)}</p>' if summary else ""}
  {f'<p class="static-venue">{e(", ".join(str(c) for c in categories))}</p>' if categories else ""}
  {f'<div class="card-links">{link_html}</div>' if link_html else ""}
</article>
<p class="static-nav"><a href="/">search the catalog</a> <a href="/papers">all papers</a></p>"""
    data = {
        "@context": "https://schema.org",
        "@type": "ScholarlyArticle",
        "headline": title,
        "name": title,
        "url": PUBLIC_URL + path,
        "description": summary,
        "author": [{"@type": "Person", "name": name} for name in authors],
    }
    if paper.get("year"):
        data["datePublished"] = str(paper["year"])
    if paper.get("venue"):
        data["isPartOf"] = {"@type": "PublicationEvent", "name": str(paper["venue"])}
    if web_link(links.get("paper")):
        data["sameAs"] = links["paper"]
    description = short_text(summary or f"{title}, in a catalog of eBPF research papers.")
    suffix = f" ({venue})" if venue else ""
    return page_html(f"{title}{suffix} | {SITE_NAME}", description, path, body, data, "article")


def all_papers_page(papers):
    e = html.escape
    newest_first = sorted(papers, key=lambda p: (-int(p["year"]) if str(p.get("year", "")).isdigit() else 0, paper_title(p)))
    items = "\n".join(
        f'<li><a href="{e(paper_path(p))}">{e(paper_title(p))}</a> <span class="static-venue">{e(venue_label(p))}</span></li>'
        for p in newest_first
    )
    body = f"""<h1 class="static-heading">All eBPF research papers</h1>
<p class="card-summary">{len(papers)} papers on eBPF and kernel extensions. <a href="/">Search and filter the catalog.</a></p>
<ul class="static-list">
{items}
</ul>"""
    data = {
        "@context": "https://schema.org",
        "@type": "CollectionPage",
        "name": "All eBPF research papers",
        "url": PUBLIC_URL + "/papers",
    }
    description = f"A list of {len(papers)} research papers on eBPF and kernel extensions, with summaries and links."
    return page_html(f"All eBPF research papers | {SITE_NAME}", description, "/papers", body, data)


def sitemap(papers):
    paths = ["/", "/papers"] + [paper_path(p) for p in papers]
    urls = "\n".join(f"  <url><loc>{html.escape(PUBLIC_URL + path)}</loc></url>" for path in paths)
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
{urls}
</urlset>
""".encode()


def robots():
    return f"User-agent: *\nAllow: /\nDisallow: /api/\n\nSitemap: {PUBLIC_URL}/sitemap.xml\n".encode()


# --------------- Request handler ---------------

class PapersHandler(SimpleHTTPRequestHandler):

    def do_GET(self):
        path = self.path.split("?", 1)[0]

        # Lets the page know whether to show the editing tools.
        if path == "/api/admin-check":
            return self._send_json(200, {"admin": LOGIN_CHECKED})

        if path == "/papers.json":
            return self._send_file(PAPERS_FILE, "application/json")

        if path == "/robots.txt":
            return self._send_bytes(robots(), "text/plain; charset=utf-8")
        if path == "/sitemap.xml":
            return self._send_bytes(sitemap(load_papers()), "application/xml; charset=utf-8")
        if path == "/papers":
            return self._send_bytes(all_papers_page(load_papers()), "text/html; charset=utf-8")
        if path.startswith("/paper/"):
            wanted = unquote(path[len("/paper/"):])
            paper = next((p for p in load_papers() if str(p.get("id")) == wanted), None)
            if not paper:
                return self.send_error(404, "Not Found")
            return self._send_bytes(paper_page(paper), "text/html; charset=utf-8")

        name = PUBLIC_FILES.get(path)
        if not name:
            return self.send_error(404, "Not Found")
        self._send_file(os.path.join(APP_DIR, name), self.guess_type(name))

    def do_POST(self):
        if self.path.split("?", 1)[0] == "/api/save":
            return self._handle_save()
        self.send_error(404, "Not Found")

    def _send_json(self, status, obj):
        body = json.dumps(obj).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _send_file(self, path, content_type):
        with open(path, "rb") as f:
            self._send_bytes(f.read(), content_type)

    def _send_bytes(self, body, content_type):
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(body)

    # ---------- /api/save ----------

    def _handle_save(self):
        # The login is a cookie, so saves are also checked to come from this site's own pages.
        if not LOGIN_CHECKED or self.headers.get("Origin") != SITE_ORIGIN:
            return self._send_json(403, {"ok": False, "error": "Forbidden"})

        try:
            length = int(self.headers.get("Content-Length", 0))
            if not 0 < length <= MAX_SAVE_BYTES:
                raise ValueError("Too large")
            data = json.loads(self.rfile.read(length))

            if not isinstance(data, list):
                raise ValueError("Expected a JSON array")

            # Written to a new file first, so a failed save can't damage the catalog.
            tmp = PAPERS_FILE + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2, ensure_ascii=False)
                f.write("\n")
            os.replace(tmp, PAPERS_FILE)

            self._send_json(200, {"ok": True, "count": len(data)})
        except Exception as e:
            self._send_json(400, {"ok": False, "error": str(e)})

    def log_message(self, format, *args):
        pass


def main():
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8080
    server = ThreadingHTTPServer((HOST, port), PapersHandler)
    print(f"Serving on http://{HOST}:{port}", flush=True)
    print(f"Papers file: {PAPERS_FILE}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")


if __name__ == "__main__":
    main()
