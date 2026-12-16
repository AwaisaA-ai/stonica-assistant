"""Audit a public website: HTTP, headers, SEO basics and broken links."""

from __future__ import annotations

import contextlib
import re
from urllib.parse import urljoin, urlparse


def _normalise(url: str) -> str:
    url = (url or "").strip()
    if not url:
        return ""
    if not url.startswith(("http://", "https://")):
        url = "https://" + url
    return url


def _text(html: str, pattern: str) -> str:
    match = re.search(pattern, html, re.IGNORECASE | re.DOTALL)
    return re.sub(r"\s+", " ", match.group(1)).strip() if match else ""


def website_audit(parameters: dict, player=None, session_memory=None) -> str:
    import requests

    url = _normalise(str(parameters.get("url") or ""))
    if not url:
        return "Which website should I audit?"
    internal_limit = int(parameters.get("internal_limit") or 10)
    timeout = int(parameters.get("timeout") or 45)

    try:
        response = requests.get(
            url, timeout=max(5, min(60, timeout)),
            headers={"User-Agent": "Stonica-Audit/1.0"},
        )
    except Exception as exc:
        return f"Could not reach {url}: {exc}"

    html = response.text or ""
    lines = [
        f"URL: {url}",
        f"Status: {response.status_code} {response.reason}",
        f"Final URL: {response.url}",
        f"Response time: {response.elapsed.total_seconds():.2f}s",
        f"Content-Type: {response.headers.get('content-type', '?')}",
        f"Size: {len(response.content) / 1024:.1f} KB",
        "",
        "Security headers:",
    ]
    for header in (
        "strict-transport-security", "content-security-policy",
        "x-frame-options", "x-content-type-options", "referrer-policy",
        "permissions-policy",
    ):
        lines.append(f"  {'OK ' if header in response.headers else 'MISSING'} {header}")

    lines.extend(["", "SEO basics:"])
    title = _text(html, r"<title[^>]*>(.*?)</title>")
    description = _text(html, r'<meta[^>]+name=["\']description["\'][^>]+content=["\'](.*?)["\']')
    h1 = _text(html, r"<h1[^>]*>(.*?)</h1>")
    canonical = _text(html, r'<link[^>]+rel=["\']canonical["\'][^>]+href=["\'](.*?)["\']')
    lines.append(f"  title: {title or 'MISSING'}")
    lines.append(f"  description: {description or 'MISSING'}")
    lines.append(f"  h1: {h1 or 'MISSING'}")
    lines.append(f"  canonical: {canonical or 'MISSING'}")
    lines.append(f"  images without alt: {len(re.findall(r'<img(?![^>]*alt=)', html, re.I))}")
    lowered = html.lower()
    has_viewport = 'name="viewport"' in lowered or "name='viewport'" in lowered
    lines.append("  viewport meta: " + ("OK" if has_viewport else "MISSING"))

    links = re.findall(r'href=["\']([^"\'#]+)["\']', html, re.I)
    internal = []
    for link in links:
        absolute = urljoin(response.url, link)
        if urlparse(absolute).netloc == urlparse(response.url).netloc:
            internal.append(absolute)
    internal = list(dict.fromkeys(internal))[:internal_limit]

    lines.extend(["", f"Internal links checked ({len(internal)}):"])
    broken = 0
    for link in internal:
        try:
            head = requests.head(link, timeout=8, allow_redirects=True)
            code = head.status_code
            if code >= 400:
                code = requests.get(link, timeout=8).status_code
        except Exception:
            code = "ERR"
        if code == "ERR" or int(code) >= 400:
            broken += 1
            lines.append(f"  {code}  {link}")
    if not internal:
        lines.append("  none found")
    elif not broken:
        lines.append("  all reachable")

    text = "\n".join(lines)
    if player is not None:
        with contextlib.suppress(Exception):
            player.show_content("WEBSITE AUDIT", text)
    return text


TOOL = {
    "name": "website_audit",
    "description": (
        "Audits a public website URL: HTTP/TLS behaviour, security headers, SEO "
        "basics, accessibility hints and broken internal links."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "url": {"type": "STRING", "description": "The website URL."},
            "internal_limit": {"type": "INTEGER", "description": "Internal links to check."},
            "timeout": {"type": "INTEGER", "description": "Per-request timeout."},
        },
        "required": ["url"],
    },
    "handler": website_audit,
}
