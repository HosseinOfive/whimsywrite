import logging
from collections.abc import Awaitable, Callable

from pydantic import BaseModel, ValidationError

from a2a.helpers import get_data_parts, new_data_part, new_task_from_user_message, new_text_message
from a2a.server.agent_execution import AgentExecutor, RequestContext
from a2a.server.events import EventQueue
from a2a.server.tasks import TaskUpdater
from a2a.types import TaskState


class JsonAgentExecutor(AgentExecutor):
    """A2A executor for agents that take one JSON object and return one JSON object.

    Protocol handling lives here; the agent's logic is just `handler(validated_input) -> model`.
    """

    def __init__(
        self,
        name: str,
        input_model: type[BaseModel],
        handler: Callable[[BaseModel], Awaitable[BaseModel]],
    ) -> None:
        self.name = name
        self.input_model = input_model
        self.handler = handler
        self.logger = logging.getLogger(name)

    async def execute(self, context: RequestContext, event_queue: EventQueue) -> None:
        task = context.current_task
        if task is None:
            task = new_task_from_user_message(context.message)
            await event_queue.enqueue_event(task)

        updater = TaskUpdater(event_queue=event_queue, task_id=task.id, context_id=task.context_id)
        await updater.update_status(
            state=TaskState.TASK_STATE_WORKING, message=new_text_message("Working...")
        )

        try:
            data = get_data_parts(context.message.parts)
            if len(data) != 1:
                raise ValueError(f"expected exactly 1 data part, got {len(data)}")
            req = self.input_model.model_validate(data[0])
        except (ValidationError, ValueError) as e:
            await updater.update_status(
                state=TaskState.TASK_STATE_FAILED, message=new_text_message(f"Invalid input: {e}")
            )
            return

        try:
            result = await self.handler(req)
        except Exception:
            self.logger.exception("%s failed", self.name)
            await updater.update_status(
                state=TaskState.TASK_STATE_FAILED, message=new_text_message(f"{self.name} failed")
            )
            return

        await updater.add_artifact(parts=[new_data_part(result.model_dump(mode="json"))])
        await updater.update_status(
            state=TaskState.TASK_STATE_COMPLETED, message=new_text_message("Done")
        )

    async def cancel(self, context: RequestContext, event_queue: EventQueue) -> None:
        raise NotImplementedError("cancel is not supported")