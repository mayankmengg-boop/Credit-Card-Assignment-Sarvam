"""Run the worker: `python -m nivara_agent start` (or `dev` for auto-reload)."""

from livekit.agents import cli

from nivara_agent.worker import server

if __name__ == "__main__":
    cli.run_app(server)
