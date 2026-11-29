from agenttg.rate_limit import RateLimiter


def test_minute_limit_and_retry_after():
    limiter = RateLimiter(per_minute=2, per_hour=100)
    assert limiter.check(1, now=100)[0] is True
    assert limiter.check(1, now=101)[0] is True
    allowed, retry = limiter.check(1, now=102)
    assert allowed is False
    assert retry > 0
    assert limiter.check(2, now=102)[0] is True  # کاربر دیگر مستقل است


def test_hour_limit():
    limiter = RateLimiter(per_minute=100, per_hour=3)
    assert limiter.check(1, now=100)[0] is True
    assert limiter.check(1, now=200)[0] is True
    assert limiter.check(1, now=300)[0] is True
    assert limiter.check(1, now=400)[0] is False
    assert limiter.check(1, now=3701)[0] is True  # پنجرهٔ ساعت پاک می‌شود
