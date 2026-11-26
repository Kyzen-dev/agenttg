import httpx
import respx

from agenttg.tools.fetch_url import fetch_url_tool

PAGE = """<html><head><title>نمونه</title><script>alert('x')</script>
<style>body{color:red}</style></head>
<body><article><h1>تیتر خبر</h1><p>متن اصلی مقاله دربارهٔ هوش مصنوعی.</p></article></body></html>"""


async def test_fetch_url_extracts_text(respx_mock):
    respx_mock.get("https://example.com/article").mock(
        return_value=httpx.Response(200, text=PAGE)
    )
    tool = fetch_url_tool()
    out = await tool.ainvoke({"url": "https://example.com/article"})
    assert "متن اصلی مقاله" in out
    assert "alert" not in out
    assert "color:red" not in out


async def test_fetch_url_http_error_returns_persian(respx_mock):
    respx_mock.get("https://example.com/404").mock(return_value=httpx.Response(404))
    tool = fetch_url_tool()
    out = await tool.ainvoke({"url": "https://example.com/404"})
    assert "🔗" in out


async def test_fetch_url_caps_output(respx_mock):
    respx_mock.get("https://example.com/long").mock(
        return_value=httpx.Response(200, text="الف" * 20000)
    )
    tool = fetch_url_tool()
    out = await tool.ainvoke({"url": "https://example.com/long"})
    assert len(out) <= 8100
    assert "ادامه دارد" in out
