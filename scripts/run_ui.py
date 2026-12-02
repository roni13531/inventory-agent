from __future__ import annotations

import os

from inventory_agent import agent
from inventory_agent.agent import (
    build_agent_graph,
    close_database_session,
    create_chat_model,
    open_database_session,
)
from inventory_agent.client import create_supabase_client
from inventory_agent.service import InventoryService
from inventory_agent.tools import build_model_tools
from inventory_agent.ui import build_app


def main() -> None:
    client = create_supabase_client()
    service = InventoryService(client)
    model_tools = build_model_tools(service)
    agent.assert_model_tool_surface(model_tools)
    model, _model_name = create_chat_model()
    open_database_session()
    try:
        graph = build_agent_graph(model, model_tools, agent.CHECKPOINTER)
        app = build_app(graph, service, model_tools)
        app.queue().launch(
            server_name=os.environ.get("GRADIO_SERVER_NAME", "127.0.0.1"),
            server_port=int(os.environ.get("GRADIO_SERVER_PORT", "7860")),
            share=False,
        )
    finally:
        close_database_session()
        try:
            client.postgrest.session.close()
        except Exception:
            pass


if __name__ == "__main__":
    main()
