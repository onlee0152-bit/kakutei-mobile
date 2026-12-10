"""育てる器の未来シミュレーション（純粋計算のみ・外部依存なし）。

毎月の積立を月複利で続けた場合の、年ごとの残高見込みを計算する。
あくまで概算の試算であり、将来の収益を保証するものではない
（画面側でも同じ注意書きを出す）。

前提:
- 利回りは年率（%）を 12 で割った月利で毎月複利計算する。
- 積立は各月の月末に入るものとして計算する（月初ではない）。
- 初期額 initial は開始時点（0年目）の残高としてそのまま利回りの対象になる。
"""
from __future__ import annotations


def monthly_projection(
    monthly_amount: float,
    annual_return_pct: float,
    years: int,
    initial: float = 0,
) -> list[float]:
    """年ごとの年末残高見込みを返す。

    戻り値は長さ years + 1 のリストで、[0] は開始時点の initial、
    [n] は n 年後の年末残高。金額は円（小数あり・丸めない）。
    """
    try:
        total_years = max(0, int(years))
    except (TypeError, ValueError):
        total_years = 0
    monthly = float(monthly_amount or 0)
    balance = float(initial or 0)
    monthly_rate = float(annual_return_pct or 0) / 100.0 / 12.0

    balances = [balance]
    for _year in range(total_years):
        for _month in range(12):
            balance = balance * (1.0 + monthly_rate) + monthly
        balances.append(balance)
    return balances


def total_contributions(monthly_amount: float, years: int, initial: float = 0) -> float:
    """n 年後までに自分で入れたお金の累計（初期額＋積立累計・運用益を含まない）。"""
    try:
        total_years = max(0, int(years))
    except (TypeError, ValueError):
        total_years = 0
    return float(initial or 0) + float(monthly_amount or 0) * 12 * total_years
