from __future__ import annotations

import threading
import uuid
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Iterator, Mapping, Sequence

import gradio as gr
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage

from .agent import (
    MAX_GRAPH_STEPS,
    assert_model_tool_surface,
    new_scenario_thread,
)
from .notebook_utils import (
    SCENARIOS,
    advance_clock,
    receive_due,
    reset_scenario,
)


_SESSION_LOCK = threading.RLock()


@dataclass(frozen=True)
class _Conversation:
    scenario: str
    thread_id: str


# BrowserState stores only an opaque session token. The actual thread ID stays in
# this server-side registry and is never stored in gr.State or browser storage.
_CONVERSATIONS: dict[str, _Conversation] = {}


def _session_key(browser_state: Any) -> str | None:
    if isinstance(browser_state, Mapping):
        key = browser_state.get("session_key")
        return str(key) if key else None
    return None


def _conversation(
    browser_state: Any, default_scenario: str = "disruption"
) -> tuple[str, _Conversation]:
    scenario = (
        str(browser_state.get("scenario", default_scenario))
        if isinstance(browser_state, Mapping)
        else default_scenario
    )
    if scenario not in SCENARIOS:
        scenario = default_scenario
    key = _session_key(browser_state)
    with _SESSION_LOCK:
        if key is not None and key in _CONVERSATIONS:
            return key, _CONVERSATIONS[key]
        key = uuid.uuid4().hex
        conversation = _Conversation(scenario, new_scenario_thread(scenario))
        _CONVERSATIONS[key] = conversation
        return key, conversation


def _browser_state(key: str, scenario: str) -> dict[str, str]:
    return {"session_key": key, "scenario": scenario}


def turn_config_for(thread_id: str) -> dict[str, Any]:
    """Use the same bounded thread configuration as the notebook agent."""
    if not thread_id or not thread_id.strip():
        raise ValueError("Pass an explicit stable thread ID for this conversation.")
    return {
        "configurable": {"thread_id": thread_id},
        "recursion_limit": MAX_GRAPH_STEPS,
    }


def history_from_state(state: Any) -> list[dict[str, str]]:
    """Convert a LangGraph checkpoint snapshot into visible user/assistant turns."""
    values = state if isinstance(state, Mapping) else getattr(state, "values", {})
    if not isinstance(values, Mapping):
        return []
    messages = values.get("messages", [])
    history: list[dict[str, str]] = []
    for message in messages or []:
        kind = getattr(message, "type", "")
        if isinstance(message, HumanMessage) or kind in {"human", "user"}:
            role = "user"
        elif isinstance(message, AIMessage) or kind in {"ai", "assistant"}:
            role = "assistant"
        else:
            continue
        content = _visible_text(getattr(message, "content", ""))
        if content:
            history.append({"role": role, "content": content})
    return history


def rebuild_history(graph: Any, thread_id: str) -> list[dict[str, str]]:
    """Reload visible chat history from the persisted checkpointer state."""
    try:
        snapshot = graph.get_state(turn_config_for(thread_id))
    except Exception:
        return []
    return history_from_state(snapshot)


def _visible_text(content: Any) -> str:
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, Sequence) and not isinstance(content, (str, bytes)):
        parts = []
        for block in content:
            if isinstance(block, Mapping) and isinstance(block.get("text"), str):
                parts.append(block["text"])
        return "".join(parts).strip()
    return ""


def format_status(context: Mapping[str, Any]) -> str:
    """Format current-run simulated date, remaining budget, and order summary."""
    state = context.get("state") or {}
    run_id = str(state.get("run_id", ""))
    budget = Decimal(str(state.get("budget", 0)))
    orders = [
        order
        for order in (context.get("open_orders") or [])
        if not run_id or str(order.get("run_id", "")) == run_id
    ]
    spent = sum((Decimal(str(order.get("total", 0))) for order in orders
                 if order.get("status") != "cancelled"), Decimal("0"))
    remaining = budget - spent

    suppliers: dict[str, str] = {}
    for row in context.get("suppliers") or []:
        supplier = row.get("supplier") or row
        supplier_id = str(supplier.get("supplier_id", ""))
        suppliers[supplier_id] = str(supplier.get("name", supplier_id))

    lines = [
        f"**Scenario:** {state.get('scenario', 'unknown')}",
        f"**Simulated date:** {state.get('simulated_date', 'unknown')}",
        f"**Budget left:** ${remaining:,.2f} of ${budget:,.2f}",
        "",
        "**Orders in this run**",
        "",
        "| Supplier | Status | Total | Expected arrival |",
        "| --- | --- | ---: | --- |",
    ]
    if not orders:
        lines.append("| — | — | — | — |")
    else:
        for order in orders:
            supplier_id = str(order.get("supplier_id", ""))
            supplier = suppliers.get(supplier_id, supplier_id or "Unknown")
            total = Decimal(str(order.get("total", 0)))
            arrival = order.get("due_date", "—")
            lines.append(
                f"| {supplier} | {order.get('status', 'unknown')} | ${total:,.2f} | {arrival} |"
            )
    return "\n".join(lines)


def handle_reset(
    scenario: str, browser_state: Any = None, message_seed: int | None = None
) -> tuple[dict[str, str], str, str]:
    """Reset a scenario and assign a new server-side conversation thread."""
    if scenario not in SCENARIOS:
        raise ValueError("unknown inventory exercise scenario")
    run_id = (reset_scenario(scenario) if message_seed is None
              else reset_scenario(scenario, message_seed))
    old_key = _session_key(browser_state)
    key = uuid.uuid4().hex
    conversation = _Conversation(scenario, new_scenario_thread(scenario))
    with _SESSION_LOCK:
        if old_key:
            _CONVERSATIONS.pop(old_key, None)
        _CONVERSATIONS[key] = conversation
    return _browser_state(key, scenario), str(run_id), conversation.thread_id


def handle_clock(days: int, browser_state: Any = None) -> tuple[str, int, str, str]:
    """Advance the active scenario clock, then call the idempotent due-receipt RPC."""
    key, conversation = _conversation(browser_state)
    if type(days) is not int or days < 0:
        raise ValueError("days must be a nonnegative integer")
    new_date = advance_clock(conversation.scenario, days)
    received = receive_due(conversation.scenario)
    return new_date, received, key, conversation.scenario


def _status(service: Any, scenario: str) -> str:
    try:
        return format_status(service._context(scenario))
    except Exception:
        return "Run status is unavailable. Check the local server output."


def _tool_names(model_tools: Sequence[Any]) -> None:
    assert_model_tool_surface(model_tools)
    forbidden = ("reset", "receive", "clock", "advance")
    if any(any(word in tool.name.lower() for word in forbidden) for tool in model_tools):
        raise ValueError("Human reset and clock controls cannot be model tools.")


def wire_chat_events(
    textbox: Any,
    send_button: Any,
    handler: Any,
    *,
    inputs: Sequence[Any],
    outputs: Sequence[Any],
) -> None:
    """Bind both keyboard submit and the visible button to one chat callback."""
    textbox.submit(handler, inputs=inputs, outputs=outputs)
    send_button.click(handler, inputs=inputs, outputs=outputs)


def _tool_calls(message: AIMessage) -> list[str]:
    return [str(call.get("name", "unknown")) for call in (message.tool_calls or [])]


def _stream_turn(
    graph: Any,
    service: Any,
    user_text: str,
    browser_state: Any,
) -> Iterator[tuple[list[dict[str, str]], str, str, str]]:
    key, conversation = _conversation(browser_state)
    history = rebuild_history(graph, conversation.thread_id)
    prompt = user_text.strip()
    if not prompt:
        yield history, "", "Enter a request to continue.", _status(service, conversation.scenario)
        return
    history.append({"role": "user", "content": prompt})
    progress = "Working…"
    status = "Refreshing status…"
    yield history, "", progress, status

    scenario_context = SystemMessage(
        content=(
            f"The active exercise scenario for this conversation is {conversation.scenario!r}. "
            "Use this scenario for every scenario tool argument unless the user explicitly "
            "asks to switch scenarios."
        )
    )
    try:
        config = turn_config_for(conversation.thread_id)
        for update in graph.stream(
            {"messages": [scenario_context, HumanMessage(content=prompt)]},
            config=config,
            stream_mode="updates",
        ):
            for node_update in update.values():
                for message in node_update.get("messages", []):
                    if isinstance(message, AIMessage):
                        for name in _tool_calls(message):
                            progress = f"Calling tool: {name}"
                            yield history, "", progress, status
                        text = _visible_text(message.content)
                        if text and not message.tool_calls:
                            history.append({"role": "assistant", "content": text})
                            progress = "Agent replied. Updating status…"
                            yield history, "", progress, status
                    elif getattr(message, "type", "") == "tool":
                        progress = f"Finished tool: {getattr(message, 'name', 'tool')}"
                        yield history, "", progress, status
        status = _status(service, conversation.scenario)
        history = rebuild_history(graph, conversation.thread_id) or history
        progress = "Ready"
        yield history, "", progress, status
    except Exception:
        # Do not surface exception strings: database driver errors can contain URIs.
        history.append(
            {
                "role": "assistant",
                "content": "I could not complete that request. Check the local server output for details.",
            }
        )
        try:
            status = _status(service, conversation.scenario)
        except Exception:
            status = "Status could not be refreshed. Check the local server output."
        yield history, "", "Request failed", status


def build_app(
    graph: Any,
    service: Any,
    model_tools: Sequence[Any],
    *,
    default_scenario: str = "disruption",
) -> gr.Blocks:
    """Build a human UI around the notebook's existing graph and service instances."""
    _tool_names(model_tools)
    if default_scenario not in SCENARIOS:
        raise ValueError("unknown inventory exercise scenario")

    with gr.Blocks(title="Inventory Agent") as app:
        gr.Markdown("# Inventory Agent\nRequests use the selected simulated inventory scenario.")
        browser_state = gr.BrowserState({})
        with gr.Row():
            scenario = gr.Dropdown(
                choices=sorted(SCENARIOS), value=default_scenario,
                label="Scenario to reset",
            )
            message_seed = gr.Number(label="Message seed (optional)", value=None, precision=0)
            reset_button = gr.Button("Reset scenario", variant="secondary")
        with gr.Row():
            days = gr.Number(label="Move clock forward (days)", value=1, precision=0, minimum=0)
            clock_button = gr.Button("Advance clock and receive due orders")
        active_label = gr.Markdown(f"**Active conversation:** {default_scenario}")
        chat = gr.Chatbot(label="Conversation", height=480)
        with gr.Row():
            message = gr.Textbox(
                label="Request", placeholder="Ask the inventory agent…", lines=2,
                scale=8,
            )
            send_button = gr.Button("Send", variant="primary", scale=1)
        progress = gr.Markdown("Ready", label="Agent progress")
        status = gr.Markdown("Loading scenario status…", label="Run status")

        def load_page(saved_state: Any, selected_scenario: str):
            key, conversation = _conversation(saved_state, default_scenario)
            rebuilt = rebuild_history(graph, conversation.thread_id)
            return (
                rebuilt,
                _status(service, conversation.scenario),
                _browser_state(key, conversation.scenario),
                f"**Active conversation:** {conversation.scenario}",
                conversation.scenario,
            )

        app.load(
            load_page,
            inputs=[browser_state, scenario],
            outputs=[chat, status, browser_state, active_label, scenario],
        )

        def submit(user_text: str, saved_state: Any):
            last_update = None
            for update in _stream_turn(graph, service, user_text, saved_state):
                last_update = update
                yield (*update, gr.update(interactive=False))
            if last_update is None:
                yield [], "", "Ready", _status(service, default_scenario), gr.update(interactive=True)
            else:
                yield (*last_update, gr.update(interactive=True))

        wire_chat_events(
            message,
            send_button,
            submit,
            inputs=[message, browser_state],
            outputs=[chat, message, progress, status, send_button],
        )

        def reset_ui(selected_scenario: str, seed: float | None, saved_state: Any):
            try:
                seed_value = None if seed is None else int(seed)
                if seed is not None and not float(seed).is_integer():
                    raise ValueError("message seed must be a whole number")
                new_state, _run_id, _thread_id = handle_reset(selected_scenario, saved_state, seed_value)
                status_text = _status(service, selected_scenario)
            except Exception:
                key, conversation = _conversation(saved_state, default_scenario)
                return (
                    [], _status(service, conversation.scenario), _browser_state(
                        key, conversation.scenario
                    ),
                    f"**Active conversation:** {conversation.scenario}", conversation.scenario,
                    "Reset failed. Check the local server output.",
                )
            return (
                [],
                status_text,
                new_state,
                f"**Active conversation:** {selected_scenario}",
                selected_scenario,
                "Scenario reset; a new conversation is ready.",
            )

        reset_button.click(
            reset_ui,
            inputs=[scenario, message_seed, browser_state],
            outputs=[chat, status, browser_state, active_label, scenario, progress],
        )

        def advance_ui(day_count: float, saved_state: Any):
            try:
                if not float(day_count).is_integer():
                    raise ValueError("days must be a whole number")
                whole_days = int(day_count)
                _new_date, _received, key, active_scenario = handle_clock(whole_days, saved_state)
                return _status(service, active_scenario), _browser_state(key, active_scenario), (
                    f"Clock advanced by {whole_days} day(s); due orders were received."
                )
            except Exception:
                key, conversation = _conversation(saved_state, default_scenario)
                return _status(service, conversation.scenario), _browser_state(
                    key, conversation.scenario
                ), "Clock move failed. Check the local server output."

        clock_button.click(
            advance_ui,
            inputs=[days, browser_state],
            outputs=[status, browser_state, progress],
        )
    return app
