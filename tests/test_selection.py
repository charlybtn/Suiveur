import unittest

from copytrader import selection


def trader(name, **overrides):
    row = {
        "cid": 1,
        "username": name,
        "type": "trader",
        "gain": 0.1,
        "riskScore": 5,
        "copiers": 200,
        "profitableMonthsPct": 0.6,
        "popularInvestor": True,
    }
    row.update(overrides)
    return row


class FilterTradersTest(unittest.TestCase):
    def test_applies_all_thresholds(self):
        rows = [
            trader("ok"),
            trader("trop_risque", riskScore=9),
            trader("peu_copieurs", copiers=10),
            trader("gain_faible", gain=-0.05),
            trader("mois_faibles", profitableMonthsPct=0.4),
            trader("sans_risque", riskScore=None),
            trader("sans_username", username=""),
            "pas un dict",
        ]
        kept = selection.filter_traders(
            rows,
            risk_score_max=6,
            copiers_min=100,
            gain_min=0.0,
            profitable_months_min=0.5,
        )
        self.assertEqual([r["username"] for r in kept], ["ok"])

    def test_missing_data_excluded_only_when_threshold_set(self):
        rows = [trader("sans_donnee", riskScore=None, copiers=None)]
        self.assertEqual(len(selection.filter_traders(rows)), 1)
        self.assertEqual(selection.filter_traders(rows, risk_score_max=8), [])

    def test_percent_scale_normalized(self):
        rows = [trader("en_pourcent", profitableMonthsPct=62), trader("en_fraction", profitableMonthsPct=0.62)]
        kept = selection.filter_traders(rows, profitable_months_min=0.6)
        self.assertEqual({r["username"] for r in kept}, {"en_pourcent", "en_fraction"})

    def test_popular_only(self):
        rows = [trader("pop"), trader("non_pop", popularInvestor=False)]
        kept = selection.filter_traders(rows, popular_only=True)
        self.assertEqual([r["username"] for r in kept], ["pop"])


class SortAndSelectTest(unittest.TestCase):
    def test_sort_descending_puts_missing_last(self):
        rows = [trader("a", gain=0.2), trader("b", gain=None), trader("c", gain=0.5)]
        ordered = selection.sort_rows(rows, "-gain")
        self.assertEqual([r["username"] for r in ordered], ["c", "a", "b"])

    def test_select_traders_preset(self):
        rows = [
            trader("bon", gain=0.2, riskScore=3, copiers=300, profitableMonthsPct=0.7),
            trader("risque", gain=0.9, riskScore=4, copiers=300, profitableMonthsPct=0.7),
            trader("moins_bon", gain=0.1, riskScore=3, copiers=300, profitableMonthsPct=0.7),
            trader("encore_moins_bon", gain=0.05, riskScore=3, copiers=300, profitableMonthsPct=0.7),
        ]
        selected = selection.select_traders(rows, preset_name="prudent", max_traders=2)
        self.assertEqual([r["username"] for r in selected], ["bon", "moins_bon"])

    def test_all_presets_cap_risk_at_3(self):
        for name in selection.PRESETS:
            self.assertEqual(selection.preset(name)["risk_score_max"], 3)

    def test_unknown_preset(self):
        with self.assertRaises(ValueError):
            selection.preset("inconnu")


class HistoryTest(unittest.TestCase):
    def test_stats_ignore_current_year(self):
        stats = selection.history_stats([(2023, 0.2), (2024, -0.01), (2025, 0.1), (2026, 0.6)], current_year=2026)
        self.assertEqual(stats["years"], 3)
        self.assertEqual(stats["losing_years"], 1)
        self.assertAlmostEqual(stats["worst_year"], -0.01)

    def test_history_ok_for_regular_traders(self):
        for gains in (
            [(2022, 0.01), (2023, 0.18), (2024, 0.20), (2025, 0.36)],
            [(2021, 0.08), (2022, 0.01), (2023, 0.14), (2024, 0.08), (2025, 0.26)],
        ):
            self.assertTrue(selection.history_ok(selection.history_stats(gains, current_year=2026)))

    def test_history_rejects_strong_or_repeated_losses(self):
        self.assertFalse(selection.history_ok(selection.history_stats([(2023, 0.2), (2024, -0.1), (2025, 0.1)], current_year=2026)))
        self.assertFalse(selection.history_ok(selection.history_stats([(2022, 0.02), (2023, -0.01), (2024, 0.1), (2025, -0.02)], current_year=2026)))
        self.assertFalse(selection.history_ok(selection.history_stats([(2024, 0.1), (2025, 0.2)], current_year=2026)))
        self.assertFalse(selection.history_ok(None))

    def test_select_with_history(self):
        rows = [
            trader("bon", gain=0.3, riskScore=3),
            trader("perte", gain=0.5, riskScore=3),
            trader("risque", gain=0.9, riskScore=4),
            trader("sans_historique", gain=0.4, riskScore=3),
        ]
        data = {
            "bon": [(2023, 0.10), (2024, 0.20), (2025, 0.15), (2026, 0.50)],
            "perte": [(2023, 0.10), (2024, -0.20), (2025, 0.15)],
            "sans_historique": None,
        }
        picked, rejected = selection.select_with_history(
            rows,
            preset_name="equilibre",
            max_traders=2,
            get_years=lambda name: data.get(name),
            current_year=2026,
        )
        self.assertEqual([r["username"] for r, _ in picked], ["bon"])
        self.assertEqual([r["username"] for r, _ in rejected], ["perte", "sans_historique"])
        self.assertEqual(picked[0][1]["years"], 3)


class AllocateTest(unittest.TestCase):
    def test_sum_equals_budget(self):
        for budget, count in [(250, 3), (250, 5), (100, 3), (99.99, 4), (10, 7)]:
            parts = selection.allocate(budget, count)
            self.assertEqual(len(parts), count)
            self.assertAlmostEqual(sum(parts), budget, places=2)

    def test_distribution(self):
        self.assertEqual(selection.allocate(250, 3), [83.34, 83.33, 83.33])

    def test_zero_count_or_budget(self):
        self.assertEqual(selection.allocate(250, 0), [])
        with self.assertRaises(ValueError):
            selection.allocate(0, 3)


class AffordableCountTest(unittest.TestCase):
    def test_minimum_200_per_trader(self):
        self.assertEqual(selection.affordable_count(250, 5), 1)
        self.assertEqual(selection.affordable_count(1000, 5), 5)
        self.assertEqual(selection.affordable_count(450, 5), 2)
        self.assertEqual(selection.affordable_count(199.99, 5), 0)
        self.assertEqual(selection.affordable_count(0, 5), 0)
        self.assertEqual(selection.affordable_count(500, 0), 0)


class ValidateAmountTest(unittest.TestCase):
    def test_valid(self):
        self.assertTrue(selection.validate_amount(200, budget=250, engaged=0)[0])
        self.assertTrue(selection.validate_amount(250, budget=250, engaged=0)[0])

    def test_rejects(self):
        self.assertFalse(selection.validate_amount(0)[0])
        self.assertFalse(selection.validate_amount(-5)[0])
        self.assertFalse(selection.validate_amount("abc")[0])
        self.assertFalse(selection.validate_amount(50)[0])
        self.assertFalse(selection.validate_amount(199)[0])
        self.assertFalse(selection.validate_amount(300)[0])
        self.assertFalse(selection.validate_amount(200, budget=250, engaged=100)[0])

    def test_budget_boundary(self):
        self.assertTrue(selection.validate_amount(200, budget=250, engaged=50)[0])
        self.assertFalse(selection.validate_amount(200, budget=250, engaged=51)[0])


if __name__ == "__main__":
    unittest.main()
