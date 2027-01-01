"""Lifecycle state machine shared by the relay, host and client."""

from __future__ import annotations

import enum
import threading


class State(enum.Enum):
    """Lifecycle state of a `NeonRelay`, `NeonHost` or `NeonClient`."""

    CREATED = "CREATED"
    STARTING = "STARTING"
    RUNNING = "RUNNING"
    STOPPING = "STOPPING"
    STOPPED = "STOPPED"
    FAILED = "FAILED"


class _Lifecycle:
    """``CREATED -> STARTING -> RUNNING | FAILED`` and ``RUNNING -> STOPPING -> STOPPED | FAILED``.

    Subclasses implement `_do_start` and `_do_stop`.
    """

    def __init__(self) -> None:
        self._state = State.CREATED
        self._state_lock = threading.Lock()

    def _do_start(self) -> None:
        raise NotImplementedError

    def _do_stop(self) -> None:
        raise NotImplementedError

    def start(self) -> None:
        """Start the component.

        Raises:
            RuntimeError: if the component is not in the ``CREATED`` state.
        """
        with self._state_lock:
            if self._state is not State.CREATED:
                raise RuntimeError(f"Cannot start from state: {self._state.value}")
            self._state = State.STARTING
        try:
            self._do_start()
        except BaseException:
            self._state = State.FAILED
            raise
        self._state = State.RUNNING

    def stop(self) -> None:
        """Stop the component.

        Raises:
            RuntimeError: if the component is not running.
        """
        with self._state_lock:
            if self._state is not State.RUNNING:
                raise RuntimeError(f"Cannot stop from state: {self._state.value}")
            self._state = State.STOPPING
        try:
            self._do_stop()
        except BaseException:
            self._state = State.FAILED
            raise
        self._state = State.STOPPED

    def _force_running(self) -> None:
        self._state = State.RUNNING

    @property
    def state(self) -> State:
        """The current lifecycle state."""
        return self._state

    @property
    def is_running(self) -> bool:
        """``True`` while the component is in the ``RUNNING`` state."""
        return self._state is State.RUNNING

    def __enter__(self):
        return self

    def __exit__(self, *_: object) -> None:
        if self._state is State.RUNNING:
            self.stop()
