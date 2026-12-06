"""One Gemini Live API session between a browser and the model.

The loop below streams the caller's voice to Gemini and streams Gemini's voice,
transcripts and tool calls back. Helpers it relies on:

- build_live_config (config.py): voice, persona, transcription, VAD and tools
- ToolRegistry.run (tools/registry.py): executes the model's function calls
- BrowserBridge (bridge.py): the browser WebSocket as seen by the agent
"""

import asyncio

from google import genai

from app.bridge import BrowserBridge
from app.config import build_live_config, settings
from app.tools.registry import ToolRegistry

client = genai.Client()  # Reads GEMINI_API_KEY, or the GOOGLE_CLOUD_* Vertex AI settings, from .env

# What arrives from session.receive(), and where it goes:
#   msg.data                                  agent voice, 24 kHz PCM  -> bridge.play()
#   server_content.input_transcription        what Gemini heard        -> bridge.transcript()
#   server_content.output_transcription       what the agent is saying -> bridge.transcript()
#   server_content.interrupted                caller barged in         -> bridge.interrupt()
#   server_content.turn_complete              agent finished its turn  -> closes the caption bubble
#   tool_call                                 "run this function"      -> registry.run()


async def run_agent(bridge: BrowserBridge) -> None:
    """Run one call: caller audio/text in, agent audio, captions and tool activity out."""
    registry = ToolRegistry(settings.tool_modules, on_event=bridge.tool_event)

    async with client.aio.live.connect(model=settings.model, config=build_live_config(settings, registry)) as session:

        async def send_inputs():
            """Forward mic audio and typed text to Gemini as they arrive."""
            async for item in bridge.inputs():
                await session.send_realtime_input(**item)

        async def answer(tool_call):
            """Run the requested tools, then hand the results back to the model."""
            await session.send_tool_response(function_responses=await registry.run(tool_call))

        async def receive_replies():
            """Play audio, handle barge-in, dispatch tool calls and forward captions."""
            while True:  # receive() ends after every turn, so loop to keep the call open
                async for msg in session.receive():
                    await bridge.play(msg.data)
                    if msg.server_content and msg.server_content.interrupted:
                        await bridge.interrupt()
                    if msg.tool_call:
                        tg.create_task(answer(msg.tool_call))  # keep audio flowing while tools run
                    await bridge.transcript(msg)

        async with asyncio.TaskGroup() as tg:
            tg.create_task(send_inputs())
            tg.create_task(receive_replies())
