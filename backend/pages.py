"""The dashboard's built pages, served beside the API when `npm run build` has made
them. In development Vite serves the dashboard instead."""

import mimetypes
from http import HTTPStatus
from typing import cast

from fastapi import FastAPI, HTTPException, Request
from fastapi.exception_handlers import http_exception_handler
from fastapi.responses import FileResponse, Response

from backend.db import ROOT

DIST = ROOT / "dashboard" / "dist"

# Windows may have another type for these in its registry, and a browser runs no
# module sent as plain text.
mimetypes.add_type("text/javascript", ".js")
mimetypes.add_type("text/css", ".css")


def page(path: str) -> FileResponse:
    """The file at a path, or the dashboard itself, which shows the page. It is looked
    up among the folder's own files, so no path can lead outside."""
    files = {
        f"/{file.relative_to(DIST).as_posix()}": file
        for file in DIST.rglob("*")
        if file.is_file()
    }
    if path in files and path != "/index.html":
        return FileResponse(files[path])
    # The other files have a hash in their names. This one is asked for again, so a
    # new build is seen at once.
    return FileResponse(files["/index.html"], headers={"Cache-Control": "no-cache"})


async def page_or_not_found(request: Request, error: Exception) -> Response:
    """Answer a request that found nothing. As this comes after every operation, none
    of them changes, and an unknown path in the API is still refused in JSON."""
    path = request.url.path
    asks_for_page = request.method in {"GET", "HEAD"} and not path.startswith("/api/")
    if asks_for_page and DIST.is_dir():
        return page(path)
    return await http_exception_handler(request, cast(HTTPException, error))


def serve_pages(app: FastAPI) -> None:
    app.add_exception_handler(HTTPStatus.NOT_FOUND, page_or_not_found)
