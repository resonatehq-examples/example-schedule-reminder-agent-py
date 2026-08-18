<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="./assets/banner-dark.png">
    <source media="(prefers-color-scheme: light)" srcset="./assets/banner-light.png">
    <img alt="Schedule Reminder Agent — Resonate example" src="./assets/banner-dark.png">
  </picture>
</p>

# Reminder AI Assistant | Resonate Example Application

**Dead Simple Autonomous Agents with Resonate's Distributed Async Await**

This example application showcases an autonomous, long-running **Reminder Assistant** powered by OpenAI and Resonate's Distributed Async Await.
Built using a minimal agent loop, the assistant can wait hours, days, or weeks without relying on cron jobs, queues, or databases－thanks to Resonate's durable execution model.

## Overview

The Reminder Assistant allows users to schedule reminders through natural language:

```
Remind me first thing in the morning, bright and early, to check out https://resonatehq.io
```

The Reminder Assistant is implemented as an agent loop using Resonate's Distributed Async Await. Distributed Async Await enables durable suspension and resumption of long-lived executions.

With Distributed Async Await, the scheduling logic is dead simple:

- The schedule function yields (i.e., sleeps) until the target time
- The system automatically resumes when the timer expires
- The AI immediately sends the reminder afterward

```mermaid
sequenceDiagram
    participant User
    participant Agent
    participant GPT-4
    participant Clock
    participant Schedule
    participant Reminder

    User->>Agent: Remind me tomorrow at 8am<br/>to check out Resonate

    Agent->>GPT-4: SYSTEM PROMPT<br/>------------------------------------<br/>Remind me tomorrow at 8am<br/>to check out Resonate

    GPT-4-->>Agent: call(current_time)

    Agent->>Clock: current_time()
    Clock-->>Agent: 2025-06-01T12:00:00Z

    Agent->>GPT-4: All previous messages<br/>------------------------------------<br/>2025-06-01T12:00:00Z
    GPT-4-->>Agent: call(schedule, timestamp="2025-06-02T08:00:00Z")

    Agent->>Schedule: schedule(timestamp="2025-06-02T08:00:00Z")

    activate Schedule

    Note over Schedule: Sleep for hours, days, weeks, or months

    Schedule-->>Agent: The current time is 2025-06-02T08:00:00Z

    deactivate Schedule

    Agent->>GPT-4: All previous messages<br/>------------------------------------<br/>The current time is<br/>2025-06-02T08:00:00Z

    GPT-4-->>Agent: call(reminder, message="Check out Resonate")

    Agent->>Reminder: reminder(message="Check out Resonate")

    Note over Reminder: Check out Resonate

    Reminder-->>Agent: The reminder has been sent successfully

    Agent->>GPT-4: All previous messages<br/>------------------------------------<br/>The reminder has been sent

     GPT-4-->>Agent: No tool call
```

## Stateful Agent = Stateless Agent + Stateful Execution

The AI Agent does not keep track of state or time, both of which are handled by Resonate: The Agent is part of a durable runtime that can wait hours, days, or weeks and still complete the task. The runtime wakes the Agent when it's time to act.

This eliminates the need for traditional scheduling infrastructure like cron jobs, message queues, or databases.

### Open AI GPT-4 & Tool Calls

The assistant leverages OpenAI’s gpt-4 model with structured function calls.

**System Prompt**

```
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
```

The model autonomously chooses from these tools:

**Tool Calls**

| Tool         | Purpose                                         |
| ------------ | ----------------------------------------------- |
| schedule     | Sleep until a given UTC time in ISO 8601 format |
| reminder     | Send a message as a reminder                    |
| current_time | Return current UTC time in ISO 8601 format      |

### Resonate

The core interaction between GPT and the tools happens inside a Resonate function. The assistant repeatedly:

#### Agent Loop

```python
async def schedule_reminder(ctx: Context, question: str, max_steps: int = 5) -> None:

    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": question}
    ]

    for step in range(max_steps):

        # Prompt the LLM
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

                # 'schedule' suspends until the reminder is due, so it needs a
                # horizon wide enough to cover the wait.
                call = ctx.options(timeout=REMINDER_HORIZON) if handler is schedule else ctx
                result = await call.run(handler, tool_args)

                messages.append({"role": "tool", "tool_call_id": tool_call.id, "content": result})
        else:
            break
```

#### Durable Suspension and Durable Resumption

Besides LLM, the highlight of this system is Resonate’s durable execution model.

When the assistant calls:

```python
async def schedule(ctx: Context, args: dict) -> str:
    delay = max(seconds_until(args["timestamp"]), 0)
    await ctx.sleep(datetime.timedelta(seconds=delay))
```

Resonate

- Suspends the computation
- Waits for hours, days, weeks, or months
- Resumes the computation－even on a different process

**A procedural programming model on top of an event driven execution model. No databases, no queues, no timers, no polling—just functions and promises**

#### How long the assistant is allowed to wait

A durable promise's timeout is a hard horizon, not a hint: when it is reached
the execution is timed out wherever it happens to be. A child execution is
additionally clamped to its parent's horizon, so a nested sleep can never
outlive the invocation that started it.

The top-level default is **one day**. A reminder for "tomorrow morning" sits
right at that edge, and anything further out is silently cut short — the sleep
is clamped, the promise times out before the reminder is due, and it never
fires.

So the horizon is set explicitly in two places, and both are required:

```python
REMINDER_HORIZON = datetime.timedelta(days=30)

# on the tool call that sleeps
call = ctx.options(timeout=REMINDER_HORIZON) if handler is schedule else ctx

# and on the top-level run
await r.options(timeout=REMINDER_HORIZON).run("remindme.1", schedule_reminder, ...)
```

Raising only one of the two does nothing: the top-level bound clamps the child,
and a generous child bound is still capped by a one-day parent. Set
`REMINDER_HORIZON` to the furthest out you ever want a reminder scheduled.

### Installation & Usage

This project uses uv, a popular Python package manager and virtual environment tool.

#### 1. Clone the repository

```
git clone https://github.com/resonatehq-examples/example-schedule-reminder-agent-py.git
cd example-schedule-reminder-agent-py
```

#### 2. Setup environment

```
uv sync
```

#### 3. Set your OpenAI API Key

```
export OPENAI_API_KEY="sk-..."
```

#### 4. Run the Agent

```
uv run schedule-reminder.py
```

To test the agent, modify the prompt at the bottom of the file:

```python
await r.options(timeout=REMINDER_HORIZON).run(
    "remindme.1",
    schedule_reminder,
    "Remind me tomorrow at 8am to check out Resonate",
).result()
```
