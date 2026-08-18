from __future__ import annotations

# Python
import asyncio
import datetime
import json
import os
from typing import TYPE_CHECKING

# Open AI
from openai import AsyncOpenAI
from openai.types.chat import ChatCompletionMessage

# Resonate HQ
from resonate.resonate import Resonate

if TYPE_CHECKING:
    from resonate.context import Context

# How far into the future this assistant is allowed to schedule.
#
# A durable promise's timeout is a hard horizon: when it is reached the
# execution is timed out wherever it happens to be. A child execution is also
# clamped to its parent's horizon, so a nested sleep can never outlive the
# invocation that started it.
#
# The top-level default is one day. A reminder for "tomorrow morning" sits right
# at that edge, and anything further out is cut short — so the horizon is set
# explicitly, both on the top-level run and on the tool call that sleeps.
REMINDER_HORIZON = datetime.timedelta(days=30)

# --- Tool Definitions ---
TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "schedule",
            "description": "Schedule a reminder",
            "parameters": {
                "type": "object",
                "properties": {
                    "timestamp": {
                        "type": "string",
                        "description": "A timestamp in UTC time in ISO 8601 format (e.g., 2025-06-01T08:00:00Z)"
                    }
                },
                "required": ["timestamp"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "reminder",
            "description": "Send a reminder",
            "parameters": {
                "type": "object",
                "properties": {
                    "message": {
                        "type": "string",
                        "description": "The reminder message"
                    }
                },
                "required": ["message"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "current_time",
            "description": "Get the current UTC time in ISO 8601 format (e.g., 2025-06-01T08:00:00Z)",
            "parameters": {
                "type": "object",
                "properties": {},
                "required": []
            }
        }
    }
]


async def prompt(ctx: Context, messages: list) -> dict:
    aiclient = ctx.get_dependency(AsyncOpenAI)
    response = await aiclient.chat.completions.create(
        model="gpt-4-1106-preview",
        messages=messages,
        tools=TOOLS,
        tool_choice="auto"
    )
    return response.choices[0].message.to_dict()


# --- Tool Handlers ---
async def schedule(ctx: Context, args: dict) -> str:
    timestamp = args["timestamp"]
    print("Scheduling reminder:", timestamp, flush=True)

    # Sleep until the requested time. A timestamp already in the past yields a
    # negative delta, which would be a backwards sleep -- fall through instead.
    delay = max(seconds_until(timestamp), 0)
    await ctx.sleep(datetime.timedelta(seconds=delay))

    return "The current time is {}".format(timestamp)


async def reminder(ctx: Context, args: dict) -> str:
    print("Sending reminder:", args["message"], flush=True)
    return "The reminder has been sent successfully"


async def current_time(ctx: Context, args: dict) -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# --- Helper Function ---
def seconds_until(timestamp: str) -> int:
    # Parse the future timestamp
    future_time = datetime.datetime.strptime(timestamp, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=datetime.timezone.utc)
    # Get the current time
    now = datetime.datetime.now(datetime.timezone.utc)
    # Compute the time delta
    delta = future_time - now
    # Return total seconds (can be negative if timestamp is in the past)
    return int(delta.total_seconds())


SYSTEM_PROMPT = """

You are a helpful assistant that schedules reminders using three tools: 'schedule', 'reminder', and 'current_time'.

Users may express reminder requests ambiguously (e.g., "tomorrow morning, bright and early"). Use your best judgment to interpret such time expressions. Do not ask for clarification.

When a user asks for a reminder:

1. Call the 'schedule' tool with the desired UTC timestamp. This pauses the conversation until that time.
2. Once the system resumes and sends you the next message, the scheduled time has arrived.
3. At that point, immediately call the `reminder` tool to send the message.

If needed, use the `current_time` tool to compute a future time.

Remember:

**you do not keep track of time.**

You are part of a durable system that can wait hours, days, or weeks and still complete the task. The system will wake you when it is time to act. Your job is to determine what to do next.

"""


async def schedule_reminder(ctx: Context, question: str, max_steps: int = 5) -> None:

    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": question}
    ]

    for step in range(max_steps):

        # Prompt the LLM. The transcript is kept as plain dicts so it stays
        # serializable when it is passed back into the next durable step.
        message = await ctx.run(prompt, messages)
        messages.append(message)

        parsed = ChatCompletionMessage.model_validate(message)

        if parsed.tool_calls:
            for tool_call in parsed.tool_calls:
                tool_name = tool_call.function.name
                tool_args = json.loads(tool_call.function.arguments)

                handler = None

                match tool_name:
                    case "schedule":
                        handler = schedule
                    case "reminder":
                        handler = reminder
                    case "current_time":
                        handler = current_time
                    case _:
                        handler = None

                if handler is None:
                    result = f"Unknown tool: {tool_name}"
                else:
                    # 'schedule' suspends until the reminder is due, so it needs a
                    # horizon wide enough to cover the wait. The others return
                    # immediately and inherit the default.
                    call = ctx.options(timeout=REMINDER_HORIZON) if handler is schedule else ctx
                    result = await call.run(handler, tool_args)

                messages.append({"role": "tool", "tool_call_id": tool_call.id, "content": result})
        else:
            break

    for m in messages:
        print(m, flush=True)


async def main() -> None:
    aiclient = AsyncOpenAI(
        api_key=os.environ.get("OPENAI_API_KEY"),
        base_url=os.environ.get("OPENAI_BASE_URL"),
    )

    r = Resonate(url=os.environ.get("RESONATE_URL", "http://localhost:8001"))
    r.with_dependency(aiclient)
    r.register(schedule_reminder)
    r.register(prompt)
    r.register(schedule)
    r.register(reminder)
    r.register(current_time)

    try:
        # The top-level timeout bounds the whole conversation, including the
        # durable sleep. Without it the run defaults to a one-day horizon and a
        # reminder set beyond that is cut short.
        await r.options(timeout=REMINDER_HORIZON).run(
            "remindme.1",
            schedule_reminder,
            "First thing tomorrow morning, remind me to check out Resonate",
        ).result()
    finally:
        await r.stop()


if __name__ == "__main__":
    asyncio.run(main())
