from agenttg.streaming import format_html


def test_format_html_bold_code_and_escape():
    assert format_html("این **مهم** است") == "این <b>مهم</b> است"
    assert format_html("کد `x=1`") == "کد <code>x=1</code>"
    assert "<script>" not in format_html("<script>alert(1)</script>")
    assert format_html("[منبع](https://example.com)") == '<a href="https://example.com">منبع</a>'


def test_format_html_plain_persian_unchanged():
    text = "سلام، امروز ۵ آذر است."
    assert format_html(text) == text
