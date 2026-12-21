from accounts import hash_password, check_password, LoginLimiter


def test_password_hashing():
    h = hash_password("correct horse")
    assert h.startswith("pbkdf2_sha256$") and "correct horse" not in h
    assert check_password("correct horse", h)
    assert not check_password("wrong", h)
    assert not check_password("x", "garbage")


def test_limiter_blocks_after_ten_failures():
    lim = LoginLimiter(max_failures=10, window=60)
    for _ in range(9):
        lim.fail("1.2.3.4")
    assert not lim.blocked("1.2.3.4")
    lim.fail("1.2.3.4")
    assert lim.blocked("1.2.3.4")
    assert not lim.blocked("5.6.7.8")
    lim.clear("1.2.3.4")
    assert not lim.blocked("1.2.3.4")
