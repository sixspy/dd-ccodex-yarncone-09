"""yarncone-09 · 并发双请求抢入篮的 pytest 入口。"""
from __future__ import annotations

from race_yc_f09_dual_stamp import assert_race, run_race


def test_dual_request_race_both_succeed_with_distinct_receipts():
    result = run_race()
    assert_race(result)
