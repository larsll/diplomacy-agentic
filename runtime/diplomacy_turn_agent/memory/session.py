"""Construct the AgentCore-backed Strands session manager used by each Runtime."""

import os

from bedrock_agentcore.memory.integrations.strands.config import AgentCoreMemoryConfig
from bedrock_agentcore.memory.integrations.strands.session_manager import (
    AgentCoreMemorySessionManager,
)


def get_memory_session_manager(
    session_id: str, actor_id: str
) -> AgentCoreMemorySessionManager | None:
    memory_id = os.getenv("DIPLOMACY_MEMORY_ID")
    if not memory_id:
        return None
    return AgentCoreMemorySessionManager(
        AgentCoreMemoryConfig(
            memory_id=memory_id,
            session_id=session_id,
            actor_id=actor_id,
        ),
        os.getenv("AWS_REGION") or os.getenv("AWS_DEFAULT_REGION"),
    )
