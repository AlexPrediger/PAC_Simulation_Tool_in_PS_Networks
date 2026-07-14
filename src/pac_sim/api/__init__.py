"""FastAPI web frontend for driving the simulation runtime.

``create_app()`` builds the application; ``app`` is a module-level instance for
``uvicorn pac_sim.api:app``. The browser UI is served at ``/`` and talks to the
REST API under ``/api`` plus a ``/ws`` WebSocket carrying the live event stream.
"""

from pac_sim.api.app import app, create_app

__all__ = ["app", "create_app"]
