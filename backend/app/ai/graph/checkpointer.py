"""LangGraph checkpoint persistence on the application's own PostgreSQL schema.

Why not `langgraph-checkpoint-postgres`: it needs the psycopg driver (the project uses
asyncpg), its async mode does not run on the Windows default event loop, and it creates
its own tables outside Alembic. This saver implements the same `BaseCheckpointSaver`
contract on SQLAlchemy/asyncpg, with tables managed by migration 0006 and a foreign key
to `conversation_threads`, so checkpoints are removed with their conversation.

Authorization is NOT done here. A checkpoint is addressed only by `thread_id`; callers
must have verified that the authenticated user owns that thread (see
`app/services/agent_service.py`). Each operation uses its own short session, so a run
never holds a connection while it waits for the model.

Simplifications (documented limits): the full checkpoint, channel values included, is
stored in one row per step (no separate blob table), and metadata filtering in `alist` is
not supported.
"""

import uuid
from collections.abc import AsyncIterator, Sequence
from typing import Annotated, Any

from fastapi import Depends
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import (
    WRITES_IDX_MAP,
    BaseCheckpointSaver,
    ChannelVersions,
    Checkpoint,
    CheckpointMetadata,
    CheckpointTuple,
    get_checkpoint_id,
    get_checkpoint_metadata,
)
from sqlalchemy import and_, delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models.agent_checkpoint import AgentCheckpoint, AgentCheckpointWrite


def _thread(config: RunnableConfig) -> uuid.UUID:
    return uuid.UUID(str(config["configurable"]["thread_id"]))


def _config(thread_id: uuid.UUID, ns: str, checkpoint_id: str) -> RunnableConfig:
    return {
        "configurable": {
            "thread_id": str(thread_id),
            "checkpoint_ns": ns,
            "checkpoint_id": checkpoint_id,
        }
    }


class PostgresCheckpointSaver(BaseCheckpointSaver[str]):
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        super().__init__()
        self._sessions = session_factory

    async def _tuple(
        self, session: AsyncSession, row: AgentCheckpoint
    ) -> CheckpointTuple:
        writes = await session.scalars(
            select(AgentCheckpointWrite)
            .where(
                AgentCheckpointWrite.thread_id == row.thread_id,
                AgentCheckpointWrite.checkpoint_ns == row.checkpoint_ns,
                AgentCheckpointWrite.checkpoint_id == row.checkpoint_id,
            )
            .order_by(AgentCheckpointWrite.task_id, AgentCheckpointWrite.idx)
        )
        return CheckpointTuple(
            config=_config(row.thread_id, row.checkpoint_ns, row.checkpoint_id),
            checkpoint=self.serde.loads_typed((row.checkpoint_type, row.checkpoint)),
            metadata=self.serde.loads_typed(
                (row.metadata_type, row.checkpoint_metadata)
            ),
            parent_config=(
                _config(row.thread_id, row.checkpoint_ns, row.parent_checkpoint_id)
                if row.parent_checkpoint_id
                else None
            ),
            pending_writes=[
                (w.task_id, w.channel, self.serde.loads_typed((w.value_type, w.value)))
                for w in writes
            ],
        )

    async def aget_tuple(self, config: RunnableConfig) -> CheckpointTuple | None:
        thread_id = _thread(config)
        ns = config["configurable"].get("checkpoint_ns", "")
        checkpoint_id = get_checkpoint_id(config)
        statement = select(AgentCheckpoint).where(
            AgentCheckpoint.thread_id == thread_id, AgentCheckpoint.checkpoint_ns == ns
        )
        if checkpoint_id:
            statement = statement.where(AgentCheckpoint.checkpoint_id == checkpoint_id)
        else:
            statement = statement.order_by(AgentCheckpoint.checkpoint_id.desc()).limit(
                1
            )
        async with self._sessions() as session:
            row = await session.scalar(statement)
            return await self._tuple(session, row) if row else None

    async def alist(
        self,
        config: RunnableConfig | None,
        *,
        filter: dict[str, Any] | None = None,
        before: RunnableConfig | None = None,
        limit: int | None = None,
    ) -> AsyncIterator[CheckpointTuple]:
        if filter:
            raise NotImplementedError("metadata filters are not supported")
        if config is None:
            return
        statement = select(AgentCheckpoint).where(
            AgentCheckpoint.thread_id == _thread(config),
            AgentCheckpoint.checkpoint_ns
            == config["configurable"].get("checkpoint_ns", ""),
        )
        if before and (before_id := get_checkpoint_id(before)):
            statement = statement.where(AgentCheckpoint.checkpoint_id < before_id)
        statement = statement.order_by(AgentCheckpoint.checkpoint_id.desc())
        if limit:
            statement = statement.limit(limit)
        async with self._sessions() as session:
            for row in (await session.scalars(statement)).all():
                yield await self._tuple(session, row)

    async def aput(
        self,
        config: RunnableConfig,
        checkpoint: Checkpoint,
        metadata: CheckpointMetadata,
        new_versions: ChannelVersions,
    ) -> RunnableConfig:
        thread_id = _thread(config)
        ns = config["configurable"].get("checkpoint_ns", "")
        checkpoint_type, checkpoint_blob = self.serde.dumps_typed(checkpoint)
        metadata_type, metadata_blob = self.serde.dumps_typed(
            get_checkpoint_metadata(config, metadata)
        )
        values = {
            "checkpoint_type": checkpoint_type,
            "checkpoint": checkpoint_blob,
            "metadata_type": metadata_type,
            "checkpoint_metadata": metadata_blob,
            "parent_checkpoint_id": config["configurable"].get("checkpoint_id"),
        }
        async with self._sessions() as session:
            await session.execute(
                insert(AgentCheckpoint)
                .values(
                    thread_id=thread_id,
                    checkpoint_ns=ns,
                    checkpoint_id=checkpoint["id"],
                    **values,
                )
                .on_conflict_do_update(
                    index_elements=["thread_id", "checkpoint_ns", "checkpoint_id"],
                    set_=values,
                )
            )
            await session.commit()
        return _config(thread_id, ns, checkpoint["id"])

    async def aput_writes(
        self,
        config: RunnableConfig,
        writes: Sequence[tuple[str, Any]],
        task_id: str,
        task_path: str = "",
    ) -> None:
        thread_id = _thread(config)
        ns = config["configurable"].get("checkpoint_ns", "")
        checkpoint_id = config["configurable"]["checkpoint_id"]
        async with self._sessions() as session:
            for idx, (channel, value) in enumerate(writes):
                value_type, blob = self.serde.dumps_typed(value)
                position = WRITES_IDX_MAP.get(channel, idx)
                statement = insert(AgentCheckpointWrite).values(
                    thread_id=thread_id,
                    checkpoint_ns=ns,
                    checkpoint_id=checkpoint_id,
                    task_id=task_id,
                    idx=position,
                    channel=channel,
                    value_type=value_type,
                    value=blob,
                    task_path=task_path,
                )
                keys = ["thread_id", "checkpoint_ns", "checkpoint_id", "task_id", "idx"]
                if position < 0:  # special channels (errors, interrupts) are replaced
                    statement = statement.on_conflict_do_update(
                        index_elements=keys,
                        set_={
                            "channel": channel,
                            "value_type": value_type,
                            "value": blob,
                        },
                    )
                else:
                    statement = statement.on_conflict_do_nothing(index_elements=keys)
                await session.execute(statement)
            await session.commit()

    async def adelete_thread(self, thread_id: str) -> None:
        await self.adelete_after(uuid.UUID(str(thread_id)), None)

    async def adelete_after(
        self, thread_id: uuid.UUID, checkpoint_id: str | None
    ) -> None:
        """Remove checkpoints (and writes) newer than `checkpoint_id`; all when None.

        Used to roll a thread back to its state before a run that failed, so a retry does
        not see the failed attempt's input twice. Checkpoint ids sort by creation time.
        """
        async with self._sessions() as session:
            for table in (AgentCheckpointWrite, AgentCheckpoint):
                condition = table.thread_id == thread_id
                if checkpoint_id is not None:
                    condition = and_(condition, table.checkpoint_id > checkpoint_id)
                await session.execute(delete(table).where(condition))
            await session.commit()

    async def alatest_id(self, thread_id: uuid.UUID) -> str | None:
        async with self._sessions() as session:
            return await session.scalar(
                select(AgentCheckpoint.checkpoint_id)
                .where(AgentCheckpoint.thread_id == thread_id)
                .order_by(AgentCheckpoint.checkpoint_id.desc())
                .limit(1)
            )


def get_session_factory() -> async_sessionmaker[AsyncSession]:
    """FastAPI dependency; tests override it to point at the test database."""
    from app.db.session import SessionLocal

    return SessionLocal


def get_checkpoint_saver(
    factory: Annotated[async_sessionmaker[AsyncSession], Depends(get_session_factory)],
) -> PostgresCheckpointSaver:
    return PostgresCheckpointSaver(factory)
