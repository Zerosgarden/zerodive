"""Entry point: `python -m brain` (started by the native app, see docs/ARCHITECTURE.md)."""

import os
import sys
import threading
import time

from . import app_link

# FIRST: keep stdout for the protocol, everything else (print, children) goes to stderr.
# In a terminal (development without the app) there is no protocol: stdout stays the terminal.
_PROTO = None if sys.stdout.isatty() else app_link.claim_stdout()

import asyncio  # noqa: E402

from claude_agent_sdk import ClaudeAgentOptions, ClaudeSDKClient  # noqa: E402

from . import config, control_server, conversation, prompts, safety, screen, state, tools, voice  # noqa: E402


def _watch_parent():
    """Exit as soon as the app is gone (never run orphaned)."""
    pid = config.PARENT_PID
    if pid <= 0:
        return

    def run():
        while True:
            time.sleep(2)
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                print("[brain] app is gone -> exit")
                os._exit(0)
            except PermissionError:
                pass
    threading.Thread(target=run, daemon=True, name="parent-watch").start()


def _options():
    config.SUPPORT.mkdir(parents=True, exist_ok=True)
    common = dict(thinking={"type": "adaptive"}, cwd=str(config.SUPPORT), env={"ENABLE_TOOL_SEARCH": "false"},
                  can_use_tool=safety.can_use_tool)
    assistant = ClaudeAgentOptions(
        model=config.MODEL, effort=config.EFFORT,
        # only these built-in tools exist at all (no Bash, no file tools); WebFetch goes through the guard
        tools=["WebSearch", "WebFetch"],
        allowed_tools=["WebSearch"] + tools.TOOL_NAMES,
        mcp_servers={"mac": tools.server()},
        system_prompt=prompts.assistant_prompt(),
        include_partial_messages=True,         # text word by word -> speak while Claude still writes
        **common)
    hands = ClaudeAgentOptions(
        model=config.HANDS_MODEL, effort=config.HANDS_EFFORT,
        tools=[], allowed_tools=list(tools.TOOL_NAMES), mcp_servers={"mac": tools.server()},
        system_prompt=prompts.hands_prompt(), **common)
    return assistant, hands


async def _run():
    loop = asyncio.get_running_loop()
    voice.speaker()
    voice.SPEAKER.prewarm([conversation.i18n.t(k) for k in ("done", "typed_ok", "submitted", "deleted", "undone",
                                                            "bye", "stopped")])
    if config.NO_MODEL:
        print("[brain] APP_NO_MODEL=1 -> without Claude (instant commands and time only)")
        await conversation.listen_loop(None, None, loop)
        return
    assistant_opts, hands_opts = _options()
    client = ClaudeSDKClient(options=assistant_opts)
    hands = ClaudeSDKClient(options=hands_opts)
    try:
        await client.connect()
        await hands.connect()
    except Exception as e:
        print(f"[brain] Claude is not available ({e}) -> running without the model")
        client = hands = None
    try:
        await conversation.listen_loop(client, hands, loop)
    finally:
        for c in (client, hands):
            if c is not None:
                try:
                    await c.disconnect()
                except Exception:
                    pass


def main():
    config.load_settings()
    link = app_link.AppLink(_PROTO, on_gone=lambda: os._exit(0))
    conversation.LINK = link
    screen.connect(link)
    tools.connect(link)
    _watch_parent()
    server = control_server.start(config.PORT, config.TOKEN, conversation.handle_request)
    if server is None:
        sys.exit(2)
    state.set_active(False)
    print(f"[brain] {config.APP_NAME} ready · language {config.LANG} · voice {config.VOICE} · model {config.MODEL}")
    try:
        asyncio.run(_run())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
