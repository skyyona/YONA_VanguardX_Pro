"""
middle/analysis/number_text.py
화면 비교 문구의 소수 자릿수 — 판정은 원래 값으로 하고 글자만 반올림해 'ATR 8.00% > 8.00%'처럼 어긋나 보이는 것을 막는다.
"""
from __future__ import annotations


def digits_vs(value: float, *limits: float, digits: int) -> int:
    """value와 limits를 같은 자릿수로 반올림해도 크고 작음이 실제와 같은 최소 자릿수 (digits부터, 최대 6)."""
    for d in range(digits, 6):
        if all((round(value, d) > round(x, d)) == (value > x)
               and (round(value, d) < round(x, d)) == (value < x) for x in limits):
            return d
    return 6
