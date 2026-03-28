"""Agentic incident workflow for POS + video + employee audio (mock-friendly)."""

from __future__ import annotations

from typing import TYPE_CHECKING

__all__ = ["LiquorStoreAgentWorkflow", "main"]

if TYPE_CHECKING:
    from workflow.run_workflow import LiquorStoreAgentWorkflow, main


def __getattr__(name: str):
    if name in ("LiquorStoreAgentWorkflow", "main"):
        from workflow import run_workflow as rw

        return getattr(rw, name)
    raise AttributeError(name)
