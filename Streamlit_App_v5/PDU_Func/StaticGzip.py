"""Sends the JavaScript and CSS files of Streamlit compressed.

Streamlit sends them as they are, about 9 MB on a first visit. The line of the server is slow,
so they are compressed once, when the image is built (python PDU_Func/StaticGzip.py), and a
browser that accepts gzip gets the small copy. A file without a copy is sent by Streamlit.
"""
import gzip
import mimetypes
import os
from pathlib import Path

MIN_BYTES = 1000


def folder():
    import streamlit
    return Path(streamlit.__file__).parent / "static"


def build():
    before = after = 0
    for f in folder().glob("static/**/*"):
        if f.suffix in (".js", ".css") and f.stat().st_size >= MIN_BYTES:
            data = f.read_bytes()
            small = gzip.compress(data, 9, mtime=0)
            f.with_name(f.name + ".gz").write_bytes(small)
            before, after = before + len(data), after + len(small)
    print(f"Compressed {before / 1e6:.1f} MB to {after / 1e6:.1f} MB")


class StaticGzip:
    def __init__(self, app):
        self.app = app
        root = folder()
        # Only these addresses are answered here, so no other file can be requested
        self.files = {"/" + f.relative_to(root).as_posix()[:-3]: f for f in root.glob("static/**/*.gz")}

    async def __call__(self, scope, receive, send):
        small = self.files.get(scope.get("path")) if scope["type"] == "http" and scope["method"] == "GET" else None
        if small:
            headers = dict(scope["headers"])
            if b"gzip" in headers.get(b"accept-encoding", b"") and b"range" not in headers:
                from starlette.responses import FileResponse
                response = FileResponse(small, media_type=mimetypes.guess_type(small.name[:-3])[0], headers={
                    "Content-Encoding": "gzip", "Vary": "Accept-Encoding",
                    "Cache-Control": "public, immutable, max-age=31536000"})
                return await response(scope, receive, send)
        await self.app(scope, receive, send)


if __name__ == "__main__":
    build()
