"""정제 규칙 테스트(Odoo 필요 없음). 실행: python -X utf8 -m unittest discover migration/tests"""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "legacy"))

import build_legacy  # noqa: E402
from mig.legacy import clean  # noqa: E402


class TestClean(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        build_legacy.build()
        cls.data, cls.issues = clean(build_legacy.DB)
        cls.rules = {}
        for i in cls.issues:
            cls.rules.setdefault(i.rule, []).append(i)

    def test_duplicate_customers_merged_by_biz_no(self):
        # C0024는 하이픈 없는 같은 사업자번호, C0025는 같은 사업자번호
        self.assertEqual(self.data.cust_map["C0024"], "C0002")
        self.assertEqual(self.data.cust_map["C0025"], "C0001")
        self.assertNotIn("C0024", self.data.customers)
        self.assertEqual(len(self.data.customers), 23)
        # 병합되면 한도는 큰 쪽
        self.assertGreaterEqual(self.data.customers["C0002"]["credit"], 50_000_000)

    def test_ar_of_merged_customer_moves_to_kept_code(self):
        self.assertEqual(self.data.ar["AR26-0071"]["cust"], "C0002")

    def test_names_trimmed_and_blank_item_name(self):
        self.assertEqual(self.data.customers["C0005"]["name"], "마루산전")
        self.assertEqual(self.data.items["F008"]["name"], "F008")
        self.assertIn("R3 품목명 없음", self.rules)

    def test_units_normalized(self):
        self.assertEqual(self.data.items["R005"]["unit"], "EA")
        self.assertEqual(self.data.items["R003"]["unit"], "M")

    def test_bom_line_with_missing_item_dropped(self):
        self.assertNotIn("R099", [c for c, _ in self.data.bom["F007"]])
        self.assertEqual(len(self.rules["R5 BOM 참조 오류"]), 1)

    def test_negative_stock_excluded(self):
        self.assertNotIn(("R007", "W02"), self.data.stock)
        self.assertTrue(all(q > 0 for q in self.data.stock.values()))

    def test_duplicate_stock_rows_summed_before_negative_check(self):
        # R014@W02: +900 행과 -120 행 -> 780. 행 단위로 마이너스만 거르면 900이 된다.
        self.assertEqual(self.data.stock[("R014", "W02")], 780)
        self.assertIn("R6 재고 중복 행", self.rules)

    def test_ar_rules(self):
        self.assertNotIn("AR26-0072", self.data.ar)   # 과입금
        self.assertNotIn("AR26-0073", self.data.ar)   # 없는 거래처
        self.assertIn("R8 과입금", self.rules)
        self.assertIn("R7 채권 거래처 없음", self.rules)
        self.assertTrue(all(a["residual"] > 0 for a in self.data.ar.values()))

    def test_every_dropped_row_is_reported(self):
        # 원본에서 빠진 마스터·BOM 행은 모두 문제 목록에 이유가 있어야 한다.
        dropped_cust = self.data.raw_counts["customers"] - len(self.data.customers)
        self.assertEqual(dropped_cust, len(self.rules["R2 중복 거래처"]))
        dropped_bom = self.data.raw_counts["bom_lines"] - sum(len(v) for v in self.data.bom.values())
        self.assertEqual(dropped_bom, len(self.rules["R5 BOM 참조 오류"]))


if __name__ == "__main__":
    unittest.main()
