"""The JavaScript and CSS files of Streamlit are sent compressed (PDU_Func/StaticGzip.py)."""
import asyncio
import gzip

import pytest

from PDU_Func import StaticGzip

CODE = b"const text = 'the same words again and again';\n" * 200


@pytest.fixture
def app(tmp_path, monkeypatch):
    js = tmp_path / "static" / "js"
    js.mkdir(parents=True)
    (js / "big.js").write_bytes(CODE)
    (js / "small.js").write_bytes(b"let a = 1;")
    (tmp_path / "index.html").write_bytes(CODE)
    monkeypatch.setattr(StaticGzip, "folder", lambda: tmp_path)
    StaticGzip.build()

    async def streamlit(scope, receive, send):
        await send({"type": "http.response.start", "status": 299, "headers": []})
        await send({"type": "http.response.body", "body": b"from streamlit"})

    return StaticGzip.StaticGzip(streamlit)


def get(app, path, method="GET", **headers):
    scope = {"type": "http", "method": method, "path": path,
             "headers": [(k.replace("_", "-").encode(), v.encode()) for k, v in headers.items()]}
    sent = []

    async def run():
        # Like a browser: the request, then nothing until the answer is complete, then gone.
        # A receive() that answers at once every time keeps Starlette waiting for ever.
        done, asked = asyncio.Event(), []

        async def receive():
            if not asked:
                asked.append(1)
                return {"type": "http.request", "body": b"", "more_body": False}
            await done.wait()
            return {"type": "http.disconnect"}

        async def send(message):
            sent.append(message)
            if message["type"] == "http.response.body" and not message.get("more_body"):
                done.set()

        await asyncio.wait_for(app(scope, receive, send), 10)

    asyncio.run(run())
    body = b"".join(m.get("body", b"") for m in sent)
    return sent[0]["status"], {k.decode().lower(): v.decode() for k, v in sent[0]["headers"]}, body


def test_big_file_is_sent_compressed(app):
    status, headers, body = get(app, "/static/js/big.js", accept_encoding="gzip, deflate, br")
    assert status == 200
    assert headers["content-encoding"] == "gzip"
    assert headers["vary"] == "Accept-Encoding"
    assert "immutable" in headers["cache-control"]
    assert "javascript" in headers["content-type"]
    assert int(headers["content-length"]) == len(body) < len(CODE) / 4
    assert gzip.decompress(body) == CODE


@pytest.mark.parametrize("path, method, headers", [
    ("/static/js/big.js", "GET", {}),                                               # no gzip in the browser
    ("/static/js/big.js", "GET", {"accept_encoding": "gzip", "range": "bytes=0-9"}),
    ("/static/js/big.js", "HEAD", {"accept_encoding": "gzip"}),
    ("/static/js/small.js", "GET", {"accept_encoding": "gzip"}),
    ("/static/js/../../index.html", "GET", {"accept_encoding": "gzip"}),
    ("/", "GET", {"accept_encoding": "gzip"}),
    ("/_stcore/health", "GET", {"accept_encoding": "gzip"}),
])
def test_everything_else_is_left_to_streamlit(app, path, method, headers):
    assert get(app, path, method, **headers)[2] == b"from streamlit"


def test_works_without_compressed_files(tmp_path, monkeypatch):
    monkeypatch.setattr(StaticGzip, "folder", lambda: tmp_path)
    assert StaticGzip.StaticGzip(None).files == {}
