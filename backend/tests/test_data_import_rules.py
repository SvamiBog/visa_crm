"""The report of an import (backlog 1.21) without a database: how many values unknown to a
list it names for the specialist's choice (backlog S23)."""

from app.core.data_format import ValueType
from app.core.data_import import MAX_CHOICES, Report


def test_the_report_names_a_thousand_unknown_values_of_a_list_and_counts_the_rest():
    """20,000 partners made the answer of the check 8.6 MB, sent on every reload of the
    page; the import takes no more choices than this anyway."""
    report = Report()
    for n in range(MAX_CHOICES + 1):
        report.seen_unknown(ValueType.PARTNER, f"партнер {n}", f"Партнёр {n}")
    # Seen again: a named value counts its rows, one past the limit is still one value.
    report.seen_unknown(ValueType.PARTNER, "партнер 0", "Партнёр 0")
    report.seen_unknown(ValueType.PARTNER, f"партнер {MAX_CHOICES}", f"Партнёр {MAX_CHOICES}")
    report.seen_unknown(ValueType.CHANNEL, "инстаграм", "Инстаграм")

    out = report.as_json()

    partners = out["unknown"]["partner"]
    assert len(partners) == MAX_CHOICES == 1000
    assert partners[0] == {"key": "партнер 0", "value": "Партнёр 0", "rows": 2}
    assert f"партнер {MAX_CHOICES}" not in {item["key"] for item in partners}
    assert out["unknown_more"] == {"partner": 1}
    assert out["unknown"]["channel"] == [{"key": "инстаграм", "value": "Инстаграм", "rows": 1}]


def test_a_report_with_few_unknown_values_counts_none_past_them():
    report = Report()
    report.seen_unknown(ValueType.REGISTRAR, "иван", "Иван")
    assert report.as_json()["unknown_more"] == {}
