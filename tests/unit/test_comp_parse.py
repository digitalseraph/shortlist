from shortlist.sources._comp import parse_comp_from_text


def test_dollar_k_range():
    assert parse_comp_from_text("$200k - $240k") == (200000, 240000)


def test_dollar_full_range():
    assert parse_comp_from_text("$200,000 to $240,000") == (200000, 240000)


def test_capital_k_no_dollar_on_right():
    assert parse_comp_from_text("$200K-240K") == (200000, 240000)


def test_em_dash_range():
    assert parse_comp_from_text("Compensation: $180k–220k base") == (180000, 220000)


def test_hourly_slash_hr_is_annualised():
    """Hourly pay is stored as a yearly figure so it compares with comp_floor_usd."""
    assert parse_comp_from_text("$45/hr") == (93_600, 93_600)


def test_hourly_range_per_hour_is_annualised():
    assert parse_comp_from_text("$45-75 per hour") == (93_600, 156_000)


def test_single_amount_with_keyword():
    assert parse_comp_from_text("Salary: $180,000") == (180000, 180000)


def test_eur_keyword():
    assert parse_comp_from_text("Salary 150-180k EUR base") == (150000, 180000)


def test_returns_none_when_no_money():
    assert parse_comp_from_text("Just a job description with no comp.") == (None, None)


def test_returns_none_for_empty():
    assert parse_comp_from_text("") == (None, None)


def test_rejects_revenue_context():
    assert parse_comp_from_text("We are a $50M ARR company growing 30% YoY") == (None, None)


def test_rejects_employee_count():
    assert parse_comp_from_text("Join our team of 500 employees building") == (None, None)


def test_rejects_funding_round():
    assert parse_comp_from_text("$15M Series A round closed") == (None, None)


def test_picks_comp_over_funding_when_both_present():
    text = "We raised $20M Series B last year. Salary range $200k-240k."
    lo, hi = parse_comp_from_text(text)
    assert lo == 200000
    assert hi == 240000


def test_swaps_inverted_range():
    assert parse_comp_from_text("$240k-200k") == (200000, 240000)


def test_clamps_implausibly_low_salary():
    assert parse_comp_from_text("Years experience: 1-5") == (None, None)


def test_bare_numbers_treated_as_thousands():
    assert parse_comp_from_text("Salary 150-180 USD base") == (150000, 180000)


def test_does_not_crash_on_lone_punctuation():
    # Regression: "[\d,]+" matched bare commas/dots and crashed _to_int with
    # ValueError("could not convert string to float: ''"). Now must return cleanly.
    for text in (",,, to ,,,", "$, - $,", ". to .", "$ - $"):
        assert parse_comp_from_text(text) == (None, None)


def test_handles_text_with_random_commas():
    # Real-world: "We pay well, $200k-240k base" — comma inside should be fine.
    assert parse_comp_from_text("We pay well, $200k-240k base") == (200000, 240000)


def test_reads_ranges_inside_html():
    """RSS and Greenhouse descriptions keep tags and entities like &mdash;."""
    text = "<p><strong>Annual Pay Range</strong><span>$180,000&mdash;$220,000 USD</span></p>"
    assert parse_comp_from_text(text) == (180000, 220000)


def test_hourly_rate_late_in_the_text_is_annualised():
    """'per hour' after the first 500 characters must not turn $45 into $45,000."""
    text = "About the team. " * 40 + "Pay: $45-$60 per hour."
    assert parse_comp_from_text(text) == (93_600, 124_800)


def test_hourly_word_elsewhere_does_not_hide_a_yearly_range():
    text = "Hourly staff get overtime. Salary range: $120,000-$150,000 per year."
    assert parse_comp_from_text(text) == (120000, 150000)


def test_prefers_the_range_next_to_a_pay_word():
    text = (
        "You will manage client budgets of $40k-$90k per project. "
        "The base salary range for this role is $150,000 - $180,000."
    )
    assert parse_comp_from_text(text) == (150000, 180000)


def test_fills_comp_from_the_description_when_the_source_has_none():
    from datetime import UTC, datetime

    from shortlist.models import RawJob
    from shortlist.sources._comp import with_comp_from_description

    raw = RawJob(
        source="ashby",
        external_id="1",
        company="Linear",
        title="Senior Product Engineer",
        url="https://example.com/1",
        posted_at=datetime(2026, 12, 1, tzinfo=UTC),
        description_md="The expected cash compensation range is $240,000–$320,000.",
    )
    assert with_comp_from_description(raw).comp_max == 320000
    given = raw.model_copy(update={"comp_min": 200000, "comp_max": 250000})
    assert with_comp_from_description(given) is given  # the source's own figure wins


def test_a_range_needs_a_currency():
    """Bare "50-60" (a team size, a weight) is not pay."""
    assert parse_comp_from_text("Teams of 50-60 engineers ship weekly.") == (None, None)


def test_small_dollar_amounts_are_not_thousands():
    """$500 is a stipend, not $500,000; only bare numbers like "150-180 USD" mean thousands."""
    assert parse_comp_from_text("A $500 stipend for your home office.") == (None, None)


def test_monthly_pay_is_annualised():
    assert parse_comp_from_text("Monthly salary: $8,000 - $10,000") == (96000, 120000)
    assert parse_comp_from_text("Fixed Monthly Salary: $800 – $1,000") == (None, None)


def test_a_dollar_range_with_cents_and_no_unit_is_hourly():
    assert parse_comp_from_text("Pay Range: $22.97 - $42.73") == (47_778, 88_878)


def test_k_on_one_side_applies_to_both():
    assert parse_comp_from_text("Salary: $150-180k") == (150000, 180000)


def test_euro_and_pound_ranges_count():
    assert parse_comp_from_text("Estimated annual salary of €66,000-91,000.") == (66000, 91000)
    assert parse_comp_from_text("Salary: £50k - £60k") == (50000, 60000)
