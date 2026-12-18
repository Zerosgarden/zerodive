"""can_use_tool guard: decides hard, before a tool runs, even if a web page tricked the model.

* WebSearch: allowed.
* WebFetch: only public http(s) addresses (urlguard.is_internal_url: no localhost/private/link-local/CGNAT hosts,
  no tricky IP notations, no user info, names must resolve to public addresses) and no blocked sites.
* The Mac tools (mcp__mac__*) are allowed; their own rules live in screen.py and in the app.
* Everything else (Bash, file tools, …) is refused – the assistant has no file access at all."""

from claude_agent_sdk import PermissionResultAllow, PermissionResultDeny

from . import config, screen
from .urlguard import host_of, is_internal_url  # noqa: F401  (re-exported for tests and callers)

ALLOWED = {"WebSearch"}


async def can_use_tool(tool_name, tool_input, context):
    if tool_name in ALLOWED or tool_name.startswith("mcp__mac__"):
        return PermissionResultAllow()
    if tool_name == "WebFetch":
        url = str(tool_input.get("url", ""))
        if is_internal_url(url):
            return PermissionResultDeny(message="Internal, local or unresolvable addresses are blocked.")
        if screen.blocked(url, config.BLOCKED):
            return PermissionResultDeny(message="That site is blocked in the settings.")
        return PermissionResultAllow()
    return PermissionResultDeny(message=f"The tool '{tool_name}' is not available to this assistant.")
