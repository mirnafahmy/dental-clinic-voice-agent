# Dental Clinic: a bilingual voice receptionist on the Gemini Live API

A real-time voice agent that answers the phone for a fictional Dubai dental clinic, in **English or Arabic**. "Layla" checks appointment availability, books and cancels visits, answers clinic questions and hands off to a human when she can't help, all by voice, with natural barge-in.

Built with Python, FastAPI, WebSockets and the `google-genai` SDK (`gemini-3.8-live`). The browser UI shows the live conversation, every tool call as it runs, and the appointments that result.

## Features

- **Live voice conversation.** Mic audio streams to Gemini and the agent's voice streams back over a single WebSocket.
- **Bilingual, with instant language switching.** Layla replies in the language the caller speaks and switches mid-call if they do.
- **Barge-in.** When the caller interrupts, queued agent audio is flushed immediately.
- **Function calling.** Five reception tools plus `end_call`: availability search, booking, cancellation, clinic info and human handoff.
- **Asynchronous tools.** The schedule lookup is declared non-blocking, so the agent keeps talking ("One moment, let me check the schedule") while it runs, then announces the result when she next pauses.
- **Safe by design.** Layla is a receptionist, not a dentist: the persona forbids diagnosis and treatment advice, and sends callers describing serious symptoms to emergency services.
- **Live transcripts and a Reception panel.** Both sides of the call are captioned, and each tool call shows its arguments, result and latency.
- **Text fallback.** Typed input goes into the same session, which is useful in a noisy room.
- **Server-side API key.** The browser never sees your credentials.

## Quickstart

You need [uv](https://docs.astral.sh/uv/) and a Gemini API key from [AI Studio](https://aistudio.google.com/apikey).

```bash
uv sync
cp .env.example .env        # then paste your GEMINI_API_KEY into .env
uv run uvicorn app.server:app
```

Open http://localhost:8000, **put on headphones**, press the mic and ask: *"Do you have a cleaning appointment next Tuesday morning?"*

To use Google Cloud / Vertex AI instead of an API key, see the options in [.env.example](.env.example).

## How it works

```mermaid
flowchart LR
    Mic[Browser mic<br/>AudioWorklet 16 kHz PCM] -- binary WS --> Bridge
    Text[Text box] -- JSON WS --> Bridge
    subgraph Server [FastAPI, your API key stays here]
        Bridge[BrowserBridge<br/>app/bridge.py] <--> Agent[run_agent<br/>app/agent.py]
        Agent -- tool_call --> Registry[ToolRegistry<br/>app/tools/registry.py]
        Registry --> Tools[clinic tools<br/>app/tools/clinic.py]
    end
    Agent <-- Live API WebSocket --> Gemini[(gemini-3.8-live)]
    Bridge -- 24 kHz PCM, transcripts, tool cards --> UI[Speakers + panels]
```

The whole Live API loop lives in [app/agent.py](app/agent.py). It does four things:

1. Opens `client.aio.live.connect(...)` with `build_live_config(...)`, which sets the voice, persona, transcription, voice activity detection and tools.
2. Forwards `bridge.inputs()` (mic audio or typed text) into `session.send_realtime_input(**item)`.
3. Loops over `session.receive()` and, for each message, plays the audio, flushes playback on `interrupted`, and forwards transcripts to the browser. `receive()` ends after every turn, which is why it sits inside `while True`.
4. Answers each `tool_call` with `session.send_tool_response(...)`, run as a separate task so audio keeps flowing while the tool executes.

Sending and receiving run concurrently in an `asyncio.TaskGroup`, so a failure in either one tears the session down cleanly.

## Engineering highlights

- **Plain Python functions become Live API tools.** Decorate a function with `@tool` and [the registry](app/tools/registry.py) builds the JSON schema from its type hints (`str`, `int`, `Literal[...]`, `X | None`) and its Google-style docstring. Adding a capability is one function.
- **Errors the caller can hear.** Raising `ToolError` sends its message back to the model to explain out loud. Any other exception is logged and replaced with a polite generic error, so the model never sees a stack trace.
- **Real scheduling logic in the tools, not the prompt.** [clinic.py](app/tools/clinic.py) builds a slot grid from opening hours, fits each treatment's duration before closing, and counts overlapping appointments against the number of treatment chairs. Closed days, past dates, times that have already passed today and off-grid times are rejected with clear messages. Cancelling an appointment frees its slot again.
- **Forgiving input handling.** Spoken treatment names resolve through aliases ("cleaning" becomes "teeth cleaning"), and a confirmation code heard as "dc 1042" still matches `DC-1042`.
- **Timezone-aware date grounding.** The system prompt is prefixed with today's date in `Asia/Dubai`, so "next Tuesday" resolves to the correct ISO date.
- **Custom audio pipeline.** The browser uses [AudioWorklets](static/audio-worklet.js) to downsample the mic to 16 kHz 16-bit mono PCM and to play 24 kHz audio from a queue that can be flushed instantly on barge-in. After `end_call`, playback drains before hanging up so the goodbye isn't cut off.
- **Swappable domain.** The persona, tools and data are configuration. See below.

## Make it your own

To build a different business, swap three files and change two lines in `.env`. You don't need to touch `agent.py`, `bridge.py` or `server.py`.

1. Write a persona, for example `app/persona/restaurant.md`.
2. Write a tools module. Type hints and the docstring become the schema the model sees:

```python
# app/tools/restaurant.py
from typing import Literal
from app.tools.registry import ToolError, tool

@tool
def book_table(name: str, people: int, area: Literal["indoor", "terrace"]) -> dict:
    """Book a restaurant table.

    Args:
        name: Guest's full name.
        people: Party size.
        area: Where the guest wants to sit.
    """
    if people > 8:
        raise ToolError("We seat at most 8 people.")  # The agent says this out loud.
    return {"confirmation": "TBL-1042", "name": name, "area": area}
```

3. Point `.env` at the new files:

```
PERSONA_FILE=app/persona/restaurant.md
TOOL_MODULES=app.tools.restaurant,app.tools.call
```

Use `@tool(blocking=False)` for slow lookups so the agent keeps talking and announces the result when it pauses.

## Project structure

```
app/
  agent.py            Live API session loop
  bridge.py           Browser WebSocket <-> agent adapter (audio, text, events)
  config.py           Settings from .env and the Live session config
  server.py           FastAPI app and WebSocket endpoint
  store.py            Appointments and handoffs, persisted to JSON
  persona/            System prompt for the agent
  data/clinic.json    Opening hours, chairs, treatments, prices and clinic facts
  tools/
    registry.py       @tool decorator, schema generation, tool execution
    clinic.py         Availability, booking, cancellation, clinic info, human handoff
    call.py           end_call
static/               Browser UI: mic capture, playback worklets, transcript and tool panels
scripts/              smoke_test.py: real session that must call check_availability
tests/                Unit tests for the registry and clinic tools
```

## Tests

```bash
uv run pytest                          # unit tests, no API key needed
uv run python scripts/smoke_test.py    # live check against the Gemini API (needs a key)
```

The unit tests cover schema generation, tool execution and error handling, and the scheduling rules: slot generation, treatment durations, closing time, chair capacity, past and closed days, and booking and cancellation. The smoke test opens a real session, asks about a cleaning by text and checks that the model calls `check_availability`.

## Longer calls and browser-direct mode

- **Longer calls.** Audio-only sessions are capped at about 15 minutes, and each connection lasts about 10 minutes. Uncomment `context_window_compression` and `session_resumption` in [config.py](app/config.py) to go beyond that.
- **Browser-direct.** This app is server-to-server, so the key never reaches the browser. To have the browser talk to Gemini directly, mint short-lived [ephemeral tokens](https://ai.google.dev/gemini-api/docs/ephemeral-tokens) on your server and never ship the real key.

## Troubleshooting

- **No mic prompt or "Permission denied".** Browsers only allow the mic on `https://` or `http://localhost`. Check the site permission next to the URL bar. On a remote machine, use `localhost` port-forwarding rather than the machine's IP.
- **Chipmunk or slow-motion audio.** Gemini expects 16 kHz 16-bit mono PCM in and sends 24 kHz out. The capture worklet resamples from your device rate and playback runs a 24 kHz `AudioContext`. If you change either side, keep those two rates.
- **The agent keeps interrupting itself.** It is hearing its own voice through your speakers. Wear headphones, or tap the mic button to mute while the agent talks. Muting sends silence, so turn-taking still works.
- **It cuts people off mid-sentence.** Voice activity detection ends a turn after `silence_duration_ms` of silence, set to 700 ms here. Keep it between 500 and 800 ms: lower values chop up speech and higher values feel sluggish.
- **The session ends after about 10 minutes.** See "Longer calls" above.

## Disclaimer

The clinic in this demo is fictional, and so are its prices, policies and opening hours. This is a demo, not a medical or production booking system.

## Background

This project started as the demo for a live-coding workshop at GDG DevFest Dubai, where the Live API loop was written from scratch in about 20 lines. This version is the finished, standalone app.
