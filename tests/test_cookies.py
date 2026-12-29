import base64
import stat
from pathlib import Path

import pytest

from bot.utils.cookies import (
    CookieManager,
    decode_cookies_base64,
    validate_netscape_cookies,
)

SAMPLE_COOKIES = (
    b"# Netscape HTTP Cookie File\n"
    b".youtube.com\tTRUE\t/\tTRUE\t2147483647\tSID\tabcdef123456\n"
)


def test_validate_and_decode_cookies() -> None:
    assert validate_netscape_cookies(SAMPLE_COOKIES) == 1
    b64 = base64.b64encode(SAMPLE_COOKIES).decode("ascii")
    assert decode_cookies_base64(b64) == SAMPLE_COOKIES

    with pytest.raises(ValueError):
        validate_netscape_cookies(b"not a cookie file")
    with pytest.raises(ValueError):
        decode_cookies_base64("!!!invalid!!!")


def test_cookie_manager_permissions_and_clear(tmp_path: Path) -> None:
    b64 = base64.b64encode(SAMPLE_COOKIES).decode("ascii")
    mgr = CookieManager(tmp_path, env_cookies_b64=b64)
    mgr.load_initial()
    assert mgr.path is not None
    assert mgr.path.exists()
    mode = stat.S_IMODE(mgr.path.stat().st_mode)
    assert mode == 0o600
    assert mgr.status == {"enabled": True, "source": "env", "entries": 1}

    mgr.clear()
    assert mgr.path is None
    assert mgr.status == {"enabled": False, "source": "none", "entries": 0}
