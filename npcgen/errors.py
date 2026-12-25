"""Errors that more than one part of NPC Forge raises or catches."""


class NotFound(KeyError):
    """A character, an item, a file or another record that was asked for does not exist: the API answers 404 to it.

    Raise this instead of a bare KeyError where a missing record is an answer and not a mistake. It is a KeyError, so code that catches
    one still works. A KeyError of any other kind is a bug, and the API reports it as one (500, with the traceback in the console)."""


class StepSkipped(Exception):
    """A step with nothing to work on because an earlier step of the same job failed (no expression made, nothing to assemble):
    it is not run and it is not an error of its own. The message says why."""
