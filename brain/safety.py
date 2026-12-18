"""can_use_tool guard: decides hard, before a tool runs, even if a web page tricked the model.

* WebSearch: allowed.
* WebFetch: only external http(s) addresses – no localhost/private/link-local/internal hosts (no SSRF, no data
  leaking to services on the user's network) and no blocked sites.
* The Mac tools (mcp__mac__*) are allowed; their own rules live in screen.py and in the app.
* Everything else (Bash, file tools, …) is refused – the assistant has no file access at all."""

import ipaddress
import re

from claude_agent_sdk import PermissionResultAllow, PermissionResultDeny

from . import config, screen

ALLOWED = {"WebSearch"}


def host_of(url):
    u = (url or "").strip().lower()
    rest = re.sub(r"^[a-z][a-z0-9+.\-]*://", "", u)
    host = rest.split("/")[0].split("?")[0].split("#")[0].split("@")[-1]
    if host.startswith("["):                     # [::1]:8080
        return host[1:].split("]")[0]
    return host.rsplit(":", 1)[0] if host.count(":") == 1 else host


def _internal_ip(host):
    try:
        if re.fullmatch(r"\d+", host):           # http://2130706433/ = 127.0.0.1
            ip = ipaddress.ip_address(int(host))
        elif re.fullmatch(r"0x[0-9a-f]+", host):
            ip = ipaddress.ip_address(int(host, 16))
        else:
            ip = ipaddress.ip_address(host)
    except ValueError:
        return None                              # not an IP literal
    if ip.version == 6 and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast \
        or ip.is_unspecified


def is_internal_url(url):
    u = (url or "").strip().lower()
    if not u.startswith(("http://", "https://")):
        return True                              # only http(s)
    host = host_of(u)
    if not host or host == "localhost" or host.endswith((".localhost", ".local", ".internal", ".lan", ".home",
                                                         ".arpa")):
        return True
    if "." not in host and ":" not in host and not re.fullmatch(r"\d+|0x[0-9a-f]+", host):
        return True                              # bare intranet names
    if re.match(r"^\d+\.\d+\.\d+\.\d+$", host) is None and re.match(r"^\d+(\.\d+){1,2}$", host):
        return True                              # short forms like 127.1
    internal = _internal_ip(host)
    return bool(internal)


async def can_use_tool(tool_name, tool_input, context):
    if tool_name in ALLOWED or tool_name.startswith("mcp__mac__"):
        return PermissionResultAllow()
    if tool_name == "WebFetch":
        url = tool_input.get("url", "")
        if is_internal_url(url):
            return PermissionResultDeny(message="Internal or local addresses are blocked.")
        if screen.blocked(host_of(url), config.BLOCKED):
            return PermissionResultDeny(message="That site is blocked in the settings.")
        return PermissionResultAllow()
    return PermissionResultDeny(message=f"The tool '{tool_name}' is not available to this assistant.")
