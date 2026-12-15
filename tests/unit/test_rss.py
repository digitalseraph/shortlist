from pathlib import Path

from shortlist.sources.feeds.rss import parse_feed

FIXTURES = Path(__file__).parent.parent / "fixtures/feeds"


def test_parse_sample_rss():
    content = (FIXTURES / "sample.rss").read_text()
    jobs = parse_feed(content, feed_url="https://acme.example/feed.rss")
    assert len(jobs) == 2
    j0 = jobs[0]
    assert j0.source == "rss"
    assert j0.title == "Senior Backend Engineer"
    assert j0.company == "Acme Careers"
    assert j0.remote is True
    assert "acme.example" in j0.external_id


def test_parse_empty_feed():
    jobs = parse_feed("<rss><channel></channel></rss>", feed_url="x")
    assert jobs == []


def test_keeps_the_whole_summary_so_late_salaries_are_read():
    """We Work Remotely puts the salary near the end of long summaries."""
    body = "<p>About us.</p>" * 300 + "<p>Salary: $175,000 - $220,000</p>"
    feed = (
        "<rss><channel><title>WWR</title><item><title>Senior Engineer</title>"
        f"<link>https://example.com/1</link><description><![CDATA[{body}]]></description>"
        "</item></channel></rss>"
    )
    [job] = parse_feed(feed, feed_url="https://wwr.example/feed.rss")
    assert "$175,000" in (job.description_md or "")
