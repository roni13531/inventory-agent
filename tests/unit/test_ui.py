from __future__ import annotations

import json
from types import SimpleNamespace
from pathlib import Path

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from inventory_agent import ui
from inventory_agent.service import InventoryService
from inventory_agent.tools import build_model_tools


def test_status_panel_formats_current_run_date_budget_and_orders():
    context = {
        "state": {
            "scenario": "disruption",
            "run_id": "current-run",
            "simulated_date": "2026-03-04",
            "budget": "20000.00",
        },
        "suppliers": [
            {"supplier": {"supplier_id": "west", "name": "West Office"}}
        ],
        "open_orders": [
            {
                "run_id": "old-run",
                "supplier_id": "west",
                "status": "received",
                "total": "900.00",
                "due_date": "2026-03-02",
            },
            {
                "run_id": "current-run",
                "supplier_id": "west",
                "status": "cancelled",
                "total": "800.00",
                "due_date": "2026-03-09",
            },
            {
                "run_id": "current-run",
                "supplier_id": "west",
                "status": "sent",
                "total": "125.50",
                "due_date": "2026-03-08",
            },
        ],
    }

    panel = ui.format_status(context)

    assert "2026-03-04" in panel
    assert "$19,874.50 of $20,000.00" in panel
    assert "West Office | sent | $125.50 | 2026-03-08" in panel
    assert "West Office | cancelled | $800.00 | 2026-03-09" in panel
    assert "2026-03-02" not in panel


def test_history_rebuilds_visible_messages_from_checkpointer_state():
    snapshot = SimpleNamespace(
        values={
            "messages": [
                HumanMessage(content="Check paper stock."),
                AIMessage(
                    content="",
                    tool_calls=[
                        {"name": "list_inventory", "args": {"scenario": "disruption"}, "id": "t1"}
                    ],
                ),
                ToolMessage(content="internal result", name="list_inventory", tool_call_id="t1"),
                AIMessage(content="Paper stock is 160 units."),
            ]
        }
    )

    class CheckpointerGraph:
        def __init__(self):
            self.config = None

        def get_state(self, config):
            self.config = config
            return snapshot

    graph = CheckpointerGraph()

    history = ui.rebuild_history(graph, "disruption:stable-thread")

    assert history == [
        {"role": "user", "content": "Check paper stock."},
        {"role": "assistant", "content": "Paper stock is 160 units."},
    ]
    assert graph.config["configurable"]["thread_id"] == "disruption:stable-thread"


def test_reset_and_clock_handlers_call_notebook_rpc_helpers(monkeypatch):
    calls = []
    monkeypatch.setattr(ui, "reset_scenario", lambda scenario: calls.append(("reset", scenario)) or "run-2")
    monkeypatch.setattr(ui, "new_scenario_thread", lambda scenario: f"{scenario}:new-thread")

    saved_state, run_id, thread_id = ui.handle_reset("budget", None)

    assert calls == [("reset", "budget")]
    assert run_id == "run-2"
    assert thread_id == "budget:new-thread"
    assert saved_state["scenario"] == "budget"

    monkeypatch.setattr(
        ui, "advance_clock", lambda scenario, days: calls.append(("advance", scenario, days)) or "2026-03-05"
    )
    monkeypatch.setattr(
        ui, "receive_due", lambda scenario: calls.append(("receive", scenario)) or 2
    )

    new_date, received, _key, scenario = ui.handle_clock(4, saved_state)

    assert calls[-2:] == [("advance", "budget", 4), ("receive", "budget")]
    assert (new_date, received, scenario) == ("2026-03-05", 2, "budget")


def test_model_tool_list_has_no_human_reset_or_clock_controls():
    tools = build_model_tools(InventoryService(object()))
    ui._tool_names(tools)

    forbidden = ("reset", "receive", "clock", "advance")
    assert not any(any(word in tool.name.lower() for word in forbidden) for tool in tools)


def test_chat_streams_tool_names_without_arguments_and_returns_answer(monkeypatch):
    class FakeGraph:
        def __init__(self):
            self.messages = []

        def get_state(self, _config):
            return SimpleNamespace(values={"messages": self.messages})

        def stream(self, inputs, *, config, stream_mode):
            assert config["configurable"]["thread_id"]
            assert stream_mode == "updates"
            self.messages.extend(inputs["messages"])
            tool_call = AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "list_inventory",
                        "args": {"scenario": "disruption", "private": "must not render"},
                        "id": "tool-1",
                    }
                ],
            )
            yield {"agent": {"messages": [tool_call]}}
            self.messages.append(ToolMessage(content="tool result", name="list_inventory", tool_call_id="tool-1"))
            yield {"tools": {"messages": [self.messages[-1]]}}
            answer = AIMessage(content="Paper stock is available.")
            self.messages.append(answer)
            yield {"agent": {"messages": [answer]}}

    class FakeService:
        @staticmethod
        def _context(_scenario):
            return {
                "state": {
                    "scenario": "disruption", "run_id": "r1",
                    "simulated_date": "2026-03-01", "budget": "20000.00",
                },
                "open_orders": [],
            }

    monkeypatch.setattr(ui, "new_scenario_thread", lambda scenario: f"{scenario}:fake-thread")
    state_key, _conversation = ui._conversation(None)
    updates = list(ui._stream_turn(FakeGraph(), FakeService(), "Check paper", {"session_key": state_key}))

    progress = [update[2] for update in updates]
    assert "Calling tool: list_inventory" in progress
    assert all("must not render" not in item for item in progress)
    assert updates[-1][0][-1] == {"role": "assistant", "content": "Paper stock is available."}
    assert "Simulated date" in updates[-1][3]


def test_send_button_and_textbox_submit_call_the_same_chat_handler():
    class Trigger:
        def __init__(self):
            self.callback = None
            self.inputs = None
            self.outputs = None

        def submit(self, callback, *, inputs, outputs):
            self.callback, self.inputs, self.outputs = callback, inputs, outputs

        def click(self, callback, *, inputs, outputs):
            self.callback, self.inputs, self.outputs = callback, inputs, outputs

    calls = []

    def chat_handler(message, browser_state):
        calls.append((message, browser_state))

    textbox = Trigger()
    send_button = Trigger()
    inputs = ["message", "browser_state"]
    outputs = ["chat", "message", "progress", "status", "send_button"]

    ui.wire_chat_events(
        textbox,
        send_button,
        chat_handler,
        inputs=inputs,
        outputs=outputs,
    )
    textbox.callback("keyboard submit", {"session_key": "session-a"})
    send_button.callback("button submit", {"session_key": "session-a"})

    assert textbox.callback is send_button.callback is chat_handler
    assert calls == [
        ("keyboard submit", {"session_key": "session-a"}),
        ("button submit", {"session_key": "session-a"}),
    ]
    assert textbox.outputs == send_button.outputs == outputs


def test_extended_notebook_checks_packaging_and_restarts_before_gradio_import():
    notebook_path = Path(__file__).parents[2] / "notebooks" / "inventory_agent_extended.ipynb"
    notebook = json.loads(notebook_path.read_text())
    cells = notebook["cells"]
    install_index = next(
        index for index, cell in enumerate(cells)
        if cell["cell_type"] == "code"
        and "_loaded_packaging_version = packaging.__version__" in "".join(cell["source"])
    )
    install_source = "".join(cells[install_index]["source"])
    assert install_source.index("packaging.__version__") < install_source.index("%pip")
    assert "%pip -q install gradio==6.32.0" in install_source
    assert "importlib.metadata.version(\"packaging\")" in install_source
    assert "if _loaded_packaging_version != _installed_packaging_version:" in install_source
    assert "Packages were upgraded; the session will restart." in install_source
    assert "os.kill(os.getpid(), 9)" in install_source
    assert "the install cell will not restart a second time" in install_source

    note = cells[install_index + 1]
    assert note["cell_type"] == "markdown"
    assert "Runtime -> Restart session" in "".join(note["source"])
    gradio_import_indexes = [
        index for index, cell in enumerate(cells)
        if cell["cell_type"] == "code" and "import gradio" in "".join(cell["source"])
    ]
    assert gradio_import_indexes and install_index < min(gradio_import_indexes)


def test_extended_notebook_has_inline_ui_fallback_after_public_launch():
    notebook_path = Path(__file__).parents[2] / "notebooks" / "inventory_agent_extended.ipynb"
    notebook = json.loads(notebook_path.read_text())
    cells = notebook["cells"]
    launch_index = next(
        index for index, cell in enumerate(cells)
        if cell["cell_type"] == "code"
        and 'gradio_app.queue().launch(share=True, server_name="0.0.0.0")'
        in "".join(cell["source"])
    )
    note = cells[launch_index + 1]
    fallback = cells[launch_index + 2]
    assert note["cell_type"] == "markdown"
    assert "If the public link does not load within a minute" in "".join(note["source"])
    assert fallback["cell_type"] == "code"
    fallback_source = "".join(fallback["source"])
    assert "gr.close_all()" in fallback_source
    assert "gradio_app = build_app(GRAPH, service, MODEL_TOOLS)" in fallback_source
    assert "gradio_app.queue().launch(share=False)" in fallback_source
