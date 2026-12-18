"""URL checks shared by the WebFetch guard (safety.py) and `open` (screen.py).

is_internal_url(url) is True (= refuse) for anything that is not a plain public http(s) address:
  * other schemes, backslashes, user info (user@host), control characters or spaces in the URL
  * localhost and private-sounding names (.local, .internal, .lan, .home, .arpa, bare intranet names)
  * IPv4 literals that are not strict dotted decimal (127.1, 2130706433, 0x7f.0.0.1, 0177.0.0.1) – browsers and
    the OS resolver read those as internal addresses although Python's ipaddress does not
  * any IP literal or DNS answer that is not globally routable (loopback, private, link-local, CGNAT, unique local,
    IPv4-mapped, multicast, reserved, unspecified). A name that cannot be resolved is refused too.
Redirects: Claude's WebFetch does not follow a redirect to another host by itself – it reports it, and the model
has to fetch the new URL, which comes through this check again.

is_payment_url(url) is True for checkout/payment pages (payment providers or checkout-like paths).
"""

import concurrent.futures
import ipaddress
import re
import socket
from urllib.parse import parse_qs, urlsplit

_PRIVATE_SUFFIXES = (".localhost", ".local", ".internal", ".lan", ".home", ".arpa", ".intranet", ".corp")
_STRICT_V4 = re.compile(r"^(25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)(\.(25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)){3}$")
_NUMERIC_LABEL = re.compile(r"^(0x[0-9a-f]*|\d+)$")   # decimal, octal (leading 0) or hex label
_BAD_CHARS = re.compile(r"[\x00-\x20\x7f\\]")


def _resolve(host, timeout=2.0):
    """All IP addresses a name resolves to (empty list = could not resolve). Replaced in tests."""
    pool = concurrent.futures.ThreadPoolExecutor(max_workers=1)
    try:
        future = pool.submit(socket.getaddrinfo, host, None, 0, socket.SOCK_STREAM)
        infos = future.result(timeout=timeout)
        return sorted({info[4][0] for info in infos})
    except Exception:
        return []
    finally:
        pool.shutdown(wait=False)


RESOLVE = {"fn": _resolve}


def ip_is_internal(ip):
    """True unless the address is globally routable unicast."""
    if isinstance(ip, str):
        try:
            ip = ipaddress.ip_address(ip.split("%")[0])
        except ValueError:
            return True
    if ip.version == 6:
        if ip.ipv4_mapped is not None:
            return True                       # ::ffff:a.b.c.d – never needed for public sites
        if ip.sixtofour is not None or ip.teredo is not None:
            return True
    return (not ip.is_global) or ip.is_multicast or ip.is_reserved or ip.is_unspecified or ip.is_loopback \
        or ip.is_link_local or ip.is_private


def host_of(url):
    """Lower-case host of a URL ('' if there is none)."""
    try:
        return (urlsplit((url or "").strip()).hostname or "").lower()
    except ValueError:
        return ""


def is_internal_url(url, resolve=True):
    raw = (url or "").strip()
    if not raw or _BAD_CHARS.search(raw):
        return True
    try:
        parts = urlsplit(raw)
    except ValueError:
        return True
    if parts.scheme.lower() not in ("http", "https"):
        return True
    netloc = parts.netloc
    if not netloc or "@" in netloc:
        return True                           # user info is a classic trick (http://127.0.0.1\@evil.com/)
    try:
        host = (parts.hostname or "").rstrip(".").lower()
        _ = parts.port                        # raises on a broken port
    except ValueError:
        return True
    if not host:
        return True
    if host == "localhost" or host.endswith(_PRIVATE_SUFFIXES):
        return True
    if ":" in host:                           # IPv6 literal
        return ip_is_internal(host)
    if _NUMERIC_LABEL.match(host.split(".")[-1]):
        # numeric last label = URL parsers treat the host as IPv4: only strict dotted decimal is accepted: only strict dotted decimal is accepted, everything else (hex, octal, short forms,
        # one big integer, leading zeros) is refused because resolvers interpret it differently
        if not _STRICT_V4.match(host):
            return True
        return ip_is_internal(host)
    if "." not in host:
        return True                           # bare intranet names
    if not re.fullmatch(r"[a-z0-9.\-]+", host):
        try:
            host.encode("idna")
        except UnicodeError:
            return True
    if resolve:
        addresses = RESOLVE["fn"](host)
        if not addresses:
            return True                       # fail closed: unknown names are not fetched
        if any(ip_is_internal(a) for a in addresses):
            return True
    return False


_PAY_HOSTS = ("paypal.com", "paypal.me", "klarna.com", "checkout.stripe.com", "buy.stripe.com", "pay.google.com",
              "payments.google.com", "adyen.com", "adyenpayments.com", "sofort.com", "klarna.net", "giropay.de",
              "paydirekt.de", "pay.amazon.com", "payments.amazon.com", "checkout.shopify.com", "shop.app",
              "braintreegateway.com", "paddle.com", "checkout.paddle.com", "secure.worldpay.com", "2checkout.com",
              "skrill.com", "paysafecard.com", "wise.com", "revolut.com", "applepay.apple.com", "pay.apple.com",
              "pay.ebay.com", "checkout.ebay.com", "unzer.com", "mollie.com", "payone.com", "computop.com")
_PAY_PATH = re.compile(r"(^|/)(checkout|check-out|payment|payments|pay|billing|kasse|bezahlen|zahlung|zahlungsart|"
                       r"cart/checkout|order/confirm|place-order|purchase|subscribe/confirm)(/|$|\?|\.|-)",
                       re.IGNORECASE)


def is_payment_url(url):
    try:
        parts = urlsplit((url or "").strip())
    except ValueError:
        return False
    host = (parts.hostname or "").lower()
    if any(host == h or host.endswith("." + h) for h in _PAY_HOSTS):
        return True
    return bool(_PAY_PATH.search(parts.path or ""))


def mailto_ok(url):
    """mailto: is allowed only as a plain address (no prefilled body/cc/bcc/subject that could leak data)."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    if parts.scheme.lower() != "mailto" or _BAD_CHARS.search(url):
        return False
    q = {k.lower() for k in parse_qs(parts.query, keep_blank_values=True)}
    return not (q & {"body", "cc", "bcc", "subject"}) and "@" in parts.path and "," not in parts.path
