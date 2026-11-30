from agenttg.tools.fetch_url import validate_url


async def test_rejects_odd_form_hosts():
    for url in (
        "http://2130706433/",
        "http://0x7f000001/",
        "http://127.1/",
        "http://0177.0.0.1/",
        "http://[::ffff:127.0.0.1]/",
        "http://100.64.0.1/",
        "http://100.127.255.254/",
    ):
        try:
            await validate_url(url, resolver=lambda host: ["93.184.216.34"])
        except ValueError:
            continue
        raise AssertionError(f"should reject {url}")


async def test_accepts_normal_public_host():
    await validate_url("https://example.com/a", resolver=lambda host: ["93.184.216.34"])
