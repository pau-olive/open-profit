import re
from urllib.parse import urlparse, parse_qs


_ASIN_RE = re.compile(r"\b([A-Z0-9]{10})\b", re.IGNORECASE)


def extract_asin(value: str | None) -> str | None:
    """Extract an Amazon ASIN from a URL or raw text.

    Returns the ASIN (10 chars, uppercase) or None if not found.
    """
    if not value:
        return None

    text = str(value).strip()
    if not text:
        return None

    # Raw ASIN
    if re.fullmatch(r"[A-Z0-9]{10}", text, flags=re.IGNORECASE):
        return text.upper()

    # Try parse as URL
    try:
        parsed = urlparse(text)
    except Exception:
        parsed = None

    candidates: list[str] = []

    if parsed and parsed.scheme and parsed.netloc:
        # Query params
        qs = parse_qs(parsed.query or "")
        for key in ("asin", "ASIN", "pd_rd_i"):
            for v in qs.get(key, []):
                m = _ASIN_RE.search(v or "")
                if m:
                    candidates.append(m.group(1))

        # Path patterns
        path = parsed.path or ""
        # Common patterns: /dp/ASIN, /gp/product/ASIN, /product/ASIN
        for pat in (r"/dp/([A-Z0-9]{10})", r"/gp/product/([A-Z0-9]{10})", r"/product/([A-Z0-9]{10})"):
            m = re.search(pat, path, flags=re.IGNORECASE)
            if m:
                candidates.append(m.group(1))

        # Fallback: any ASIN-looking token in full URL
        m = _ASIN_RE.search(text)
        if m:
            candidates.append(m.group(1))
    else:
        # Not a URL: just scan text
        m = _ASIN_RE.search(text)
        if m:
            candidates.append(m.group(1))

    if not candidates:
        return None

    # Prefer the first match; normalize case
    return candidates[0].upper()


def get_amazon_domain(url: str | None, default: str = "amazon.es") -> str:
    """Extract the Amazon domain (e.g., amazon.fr) from a URL."""
    if not url:
        return default
    
    raw = str(url).lower()
    valid_domains = [
        "amazon.com.be", "amazon.com.tr", "amazon.co.uk",
        "amazon.es", "amazon.de", "amazon.fr", "amazon.it",
        "amazon.nl", "amazon.pl", "amazon.se",
    ]
    for d in valid_domains:
        if d in raw:
            return d
    return default


def normalize_amazon_url(url: str | None, domain: str = "www.amazon.es", force_domain: str | None = None) -> str | None:
    """Normalize an Amazon product URL to a canonical /dp/ASIN form.

    If force_domain is given, always uses that domain regardless of the URL's original domain.
    Otherwise detects the domain from the URL, falling back to `domain`.
    """
    if not url:
        return None

    raw = str(url).strip()
    if not raw:
        return None

    asin = extract_asin(raw)
    if asin:
        if force_domain:
            return f"https://{force_domain}/dp/{asin}"

        # Detectar el dominio original si es un amazon europeo o .com
        detected_domain = domain
        valid_domains = [
            "amazon.com.be", "amazon.com.tr", "amazon.co.uk",
            "amazon.es", "amazon.de", "amazon.fr", "amazon.it",
            "amazon.nl", "amazon.pl", "amazon.se",
        ]
        for d in valid_domains:
            if d in raw.lower():
                detected_domain = f"www.{d}" if not d.startswith("www.") else d
                # Si el dominio en la URL ya tiene www o no, intentamos preservarlo
                if f"www.{d}" in raw.lower():
                    detected_domain = f"www.{d}"
                else:
                    detected_domain = d
                break

        return f"https://{detected_domain}/dp/{asin}"

    return raw

