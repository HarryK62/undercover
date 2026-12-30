"""Serve the context layer on the laptop: `uv run -m context`."""

from context.server import build_server

PORT = 8006


def main() -> None:
    print(f"The context layer is at http://127.0.0.1:{PORT}/mcp", flush=True)
    build_server(port=PORT, log_level="WARNING").run("streamable-http")


if __name__ == "__main__":
    main()
