"""The UnderCover Copilot on AgentCore Runtime: the file Runtime starts for it.

The Copilot is the AgentCore app in agent/copilot_entrypoint.py, which npm run dev
serves on the laptop. It is packaged with the claim agent, and has a runtime of its own.
"""

from agent.copilot_entrypoint import app

if __name__ == "__main__":
    app.run()
