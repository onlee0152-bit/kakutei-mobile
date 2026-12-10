"""un_simulation.py の単体テスト（外部依存なし）。

実行: python3 -m unittest discover -s tests -v
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from un_simulation import monthly_projection, total_contributions  # noqa: E402


class MonthlyProjectionTest(unittest.TestCase):
    def test_zero_return_is_linear(self):
        # 利回り 0% なら、残高は初期額＋積立の単純合計になる
        result = monthly_projection(10000, 0, 10, initial=0)
        self.assertEqual(len(result), 11)
        self.assertAlmostEqual(result[0], 0.0)
        self.assertAlmostEqual(result[1], 120000.0)
        self.assertAlmostEqual(result[10], 1200000.0)

    def test_year_zero_returns_initial_only(self):
        self.assertEqual(monthly_projection(10000, 5, 0, initial=50000), [50000.0])

    def test_initial_grows_without_contributions(self):
        # 積立なしでも初期額は複利で増える（年利 12% ≒ 月利 1%）
        result = monthly_projection(0, 12, 1, initial=100000)
        self.assertAlmostEqual(result[1], 100000 * (1.01**12), places=2)

    def test_monthly_compounding_matches_annuity_formula(self):
        # 月末積立の年金終価: PMT * ((1+r)^n - 1) / r （r=月利 1%、n=12）
        result = monthly_projection(10000, 12, 1, initial=0)
        expected = 10000 * ((1.01**12 - 1) / 0.01)
        self.assertAlmostEqual(result[1], expected, places=2)

    def test_balances_increase_with_positive_return(self):
        result = monthly_projection(20000, 5, 30, initial=100000)
        self.assertEqual(len(result), 31)
        for prev, cur in zip(result, result[1:]):
            self.assertGreater(cur, prev)
        # 30年後は元本（100,000 + 20,000*12*30 = 7,300,000）より大きいはず
        self.assertGreater(result[30], 7300000.0)

    def test_zero_inputs_stay_zero(self):
        self.assertEqual(monthly_projection(0, 0, 5), [0.0] * 6)

    def test_negative_years_treated_as_zero(self):
        self.assertEqual(monthly_projection(10000, 5, -3, initial=1000), [1000.0])


class TotalContributionsTest(unittest.TestCase):
    def test_contributions_exclude_gains(self):
        self.assertAlmostEqual(total_contributions(10000, 10, initial=50000), 1250000.0)

    def test_contributions_zero_years(self):
        self.assertAlmostEqual(total_contributions(10000, 0, initial=50000), 50000.0)


if __name__ == "__main__":
    unittest.main()
