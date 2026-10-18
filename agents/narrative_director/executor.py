import logging

from pydantic import ValidationError

from a2a.helpers import (
    get_data_parts,
    new_data_part,
    new_task_from_user_message,
    new_text_message,
)
from a2a.server.agent_execution import AgentExecutor, RequestContext
from a2a.server.events import EventQueue
from a2a.server.tasks import TaskUpdater
from a2a.types import TaskState

from agent import NarrativeInput, run_narrative

logger = logging.getLogger("narrative_director")


class NarrativeDirectorExecutor(AgentExecutor):
    async def execute(self, context: RequestContext, event_queue: EventQueue) -> None:
        # 1. Every A2A request runs inside a Task. Create one if this is a fresh request.
        task = context.current_task
        if task is None:
            task = new_task_from_user_message(context.message)
            await event_queue.enqueue_event(task)

        updater = TaskUpdater(event_queue=event_queue, task_id=task.id, context_id=task.context_id)
        await updater.update_status(
            state=TaskState.TASK_STATE_WORKING,
            message=new_text_message("Writing story segment..."),
        )

        # 2. Unpack and validate. We expect exactly one JSON data part.
        try:
            data = get_data_parts(context.message.parts)
            if len(data) != 1:
                raise ValueError(f"expected exactly 1 data part, got {len(data)}")
            req = NarrativeInput.model_validate(data[0])
        except (ValidationError, ValueError) as e:
            # Caller's fault: say exactly what was wrong.
            await updater.update_status(
                state=TaskState.TASK_STATE_FAILED,
                message=new_text_message(f"Invalid input: {e}"),
            )
            return

        # 3. Do the work. Unexpected errors: full log here, generic message to the caller.
        try:
            result = await run_narrative(req)
        except Exception:
            logger.exception("narrative generation failed")
            await updater.update_status(
                state=TaskState.TASK_STATE_FAILED,
                message=new_text_message("Narrative generation failed"),
            )
            return

        # 4. The result is an artifact holding one JSON data part. Then mark the task complete.
        await updater.add_artifact(parts=[new_data_part(result.model_dump())])
        await updater.update_status(
            state=TaskState.TASK_STATE_COMPLETED,
            message=new_text_message("Done"),
        )

    async def cancel(self, context: RequestContext, event_queue: EventQueue) -> None:
        # One-shot ~3s generation; there's nothing meaningful to cancel mid-flight.
        raise NotImplementedError("cancel is not supported")