"""Registry of running Strands agents, so a cancel request can stop one."""

from strands.hooks import BeforeInvocationEvent, HookProvider

running: dict[tuple[str, str], object] = {}


def cancel_run(user_id: str, session_id: str, message: object = None) -> None:
    """Stop the run. `message` is the reply text the user saw; it is saved as the reply."""
    agent = running.get((user_id, session_id))
    if agent is None:
        return
    if isinstance(message, str) and message:
        agent.cancel(message=message)
    else:
        agent.cancel()


class TrackRun(HookProvider):
    """Hook for agents the framework builds, so they register themselves when they start."""

    def __init__(self, user_id: str, session_id: str):
        self.key = (user_id, session_id)

    def register_hooks(self, registry, **kwargs):
        registry.add_callback(
            BeforeInvocationEvent, lambda e: running.__setitem__(self.key, e.agent)
        )
