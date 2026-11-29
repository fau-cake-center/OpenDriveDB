import datetime as dt
import time

import pytest

from opendrivedb import access
from opendrivedb.associate import ClipTime, TripWindow, associate, case_code
from opendrivedb.layout import parse_clip, parse_rel_path
from opendrivedb.probe import valid_timeline
from opendrivedb.storage import LocalReadOnlyStorage, ReadOnlyViolation


def test_storage_refuses_writes(tmp_path):
    (tmp_path / "a.bin").write_bytes(b"x")
    s = LocalReadOnlyStorage(tmp_path)
    for mode in ("wb", "ab", "r+b", "w"):
        with pytest.raises(ReadOnlyViolation):
            s.open("a.bin", mode)
    for fn in (s.write, s.remove, s.rename, s.mkdir):
        with pytest.raises(ReadOnlyViolation):
            fn("a.bin")
    with pytest.raises(ValueError):
        s.open("../escape", "rb")
    assert s.open("a.bin").read() == b"x"


def test_layout_parsing():
    c = parse_clip("1003_1004", "2023-08-05", "T091740000100.asf")
    assert c and c.channel == "1" and c.hms == "091740" and c.clip_key == "1003_1004/2023-08-05/T091740"
    assert parse_rel_path("D1/Video/2023-08-05/T091740000000.asf").channel == "0"
    assert parse_clip("D1", "2023-08-05", "notes.txt") is None
    assert not parse_clip("D1", "1970-01-01", "T000000000000.asf").date_plausible()
    assert not parse_clip("D1", "2033-02-01", "T000000000000.asf").date_plausible()


def test_valid_timeline_drops_trailing_jump():
    times = [i / 15 for i in range(1470)] + [12430.789, 12430.856, 12430.922]
    dur, n = valid_timeline(times)
    assert n == 1470 and abs(dur - 98.0) < 0.01


def _t(h, m=0):
    return dt.datetime(2024, 1, 1, h, m, tzinfo=dt.timezone.utc)


def test_association_rules():
    clips = [ClipTime("a", _t(9, 1), 60), ClipTime("b", _t(12), 60), ClipTime("c", _t(15), 60),
             ClipTime("d", _t(15, 3), 60), ClipTime("e", None, 60)]
    trips = [TripWindow(1, _t(9), _t(9, 30)), TripWindow(2, _t(11, 50), _t(12, 30)),
             TripWindow(3, _t(11, 58), _t(12, 10)), TripWindow(4, _t(20), _t(21))]
    r = associate(clips, trips)
    assert r.matched == {1: ["a"]}
    assert r.ambiguous == {"b": [2, 3]}
    assert r.orphan_trips == [4]                      # 2 and 3 are contested, not orphans
    assert r.sessions == [["c", "d"]] and r.untimed == ["e"]


def test_case_codes_missing_is_not_present():
    assert case_code("summary_only", "summary_only") == "A"
    assert case_code("summary_only", "not_found") == "B"
    assert case_code("not_found", "summary_only") == "C"
    assert case_code("no_telemetry", "no_telemetry") == "D"


def test_signed_urls_expire_and_bind_subject():
    q = access.sign("k", "/media/x.mp4", "alice", 60)
    assert access.verify_signature("k", "/media/x.mp4", "alice", q["exp"], q["sig"])
    assert not access.verify_signature("k", "/media/x.mp4", "bob", q["exp"], q["sig"])
    assert not access.verify_signature("k", "/media/y.mp4", "alice", q["exp"], q["sig"])
    old = access.sign("k", "/media/x.mp4", "alice", -1)
    assert not access.verify_signature("k", "/media/x.mp4", "alice", old["exp"], old["sig"])
    assert int(q["exp"]) > time.time()


def test_static_token_provider():
    t1, t2 = "a" * 20, "b" * 20
    p = access.StaticTokenProvider(f"{t1}=alice, {t2}=bob, short=eve, dev-token-change-me-1234=mallory")
    assert p.authenticate(f"Bearer {t2}").id == "bob"
    with pytest.raises(access.AuthError):
        p.authenticate("Bearer nope")
    with pytest.raises(access.AuthError):
        p.authenticate(None)
    # weak and placeholder tokens are never accepted
    for bad in ("short", "dev-token-change-me-1234"):
        with pytest.raises(access.AuthError):
            p.authenticate(f"Bearer {bad}")


def test_placeholder_signing_key_is_replaced():
    for weak in ("", "change-me", "change-me-dev-only", "too-short"):
        assert access.effective_signing_key(weak) != weak
    strong = "k" * 40
    assert access.effective_signing_key(strong) == strong
