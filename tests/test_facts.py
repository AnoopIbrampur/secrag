from collections import Counter

from secrag import facts

HEADER = """
<div style="display:none"><ix:header>
<ix:hidden><ix:nonFraction name="us-gaap:Hidden" contextRef="d" unitRef="usd">9</ix:nonFraction></ix:hidden>
<ix:resources>
<xbrli:context id="d"><xbrli:entity><xbrli:identifier>1</xbrli:identifier></xbrli:entity>
<xbrli:period><xbrli:startDate>2025-01-01</xbrli:startDate><xbrli:endDate>2025-12-31</xbrli:endDate></xbrli:period></xbrli:context>
<xbrli:context id="seg"><xbrli:entity><xbrli:identifier>1</xbrli:identifier><xbrli:segment>
<xbrldi:explicitMember dimension="us-gaap:StatementBusinessSegmentsAxis">t:CloudMember</xbrldi:explicitMember>
</xbrli:segment></xbrli:entity>
<xbrli:period><xbrli:startDate>2025-01-01</xbrli:startDate><xbrli:endDate>2025-12-31</xbrli:endDate></xbrli:period></xbrli:context>
<xbrli:context id="i"><xbrli:entity><xbrli:identifier>1</xbrli:identifier></xbrli:entity>
<xbrli:period><xbrli:instant>2025-12-31</xbrli:instant></xbrli:period></xbrli:context>
<xbrli:unit id="usd"><xbrli:measure>iso4217:USD</xbrli:measure></xbrli:unit>
<xbrli:unit id="eps"><xbrli:divide><xbrli:unitNumerator><xbrli:measure>iso4217:USD</xbrli:measure></xbrli:unitNumerator>
<xbrli:unitDenominator><xbrli:measure>xbrli:shares</xbrli:measure></xbrli:unitDenominator></xbrli:divide></xbrli:unit>
</ix:resources></ix:header></div>
"""


def tag(concept, text, ctx="d", unit="usd", extra='format="ixt:num-dot-decimal"'):
    return (f'<ix:nonFraction name="{concept}" contextRef="{ctx}" unitRef="{unit}" {extra}>'
            f'{text}</ix:nonFraction>')


def extract(body, stats=None):
    return facts.extract_facts(f"<html><body>{HEADER}{body}</body></html>", stats)


def test_scale_sign_zerodash_and_units():
    got = extract(
        "<table><tr><td>&#160;</td><td>Other  income</td><td>("
        + tag("t:A", "1,234", extra='format="ixt:numdotdecimal" scale="6" sign="-"')
        + ")</td><td>" + tag("t:B", "—", extra='format="ixt:fixed-zero" scale="6" sign="-"')
        + "</td><td>" + tag("t:C", "6.13", unit="eps")
        + "</td><td>" + tag("t:D", "4.5", extra='format="ixt:num-dot-decimal" scale="-2"')
        + "</td><td>" + tag("t:E", "-", ctx="i", extra='format="ixt:zerodash"')
        + "</td></tr></table>")
    assert [f.value for f in got] == ["-1234000000", "0", "6.13", "0.045", "0"]
    assert got[0].displayed == "1,234"
    assert [got[0].unit, got[2].unit] == ["USD", "USD/shares"]
    assert all(f.in_table and f.row_label == "Other income" and f.surrounding == "" for f in got)
    assert (got[0].period_start, got[0].period_end) == ("2025-01-01", "2025-12-31")
    assert (got[4].period_start, got[4].period_end) == (None, "2025-12-31")


def test_dimensioned_facts_are_separated_and_hidden_skipped():
    got = extract("<table><tr><td>Revenue</td><td>" + tag("us-gaap:Revenues", "100")
                  + "</td><td>" + tag("us-gaap:Revenues", "40", ctx="seg") + "</td></tr></table>")
    assert [f.concept for f in got] == ["us-gaap:Revenues"] * 2
    assert got[0].dimensions == {}
    assert got[1].dimensions == {"us-gaap:StatementBusinessSegmentsAxis": "t:CloudMember"}
    assert facts.sanity_values(got, "2025-12-31")["revenue"] == ("100", "Revenues")


def test_nested_prose_words_and_nil():
    stats = Counter()
    inner = tag("t:Inner", "5", extra='format="ixt:num-dot-decimal" scale="9"')
    got = extract(
        '<ix:nonNumeric name="t:Note" contextRef="d"><p>' + "x " * 300 + "We repurchased $"
        + tag("t:Outer", inner) + " billion of stock in "
        + tag("t:N", "three", unit="n", extra='format="ixt-sec:numwordsen"')
        + " programs.</p></ix:nonNumeric>"
        + '<ix:nonFraction name="t:Nil" contextRef="d" unitRef="usd" xsi:nil="true"/>' + "<p>after "
        + tag("t:After", "7") + "</p>"
        + tag("t:Bad", "?", extra='format="ixt:unknown"'), stats)
    assert [(f.concept, f.value) for f in got] == [
        ("t:Outer", "5"), ("t:Inner", "5000000000"), ("t:N", "3"), ("t:After", "7")]
    assert not got[0].in_table and "We repurchased $5 billion" in got[0].surrounding
    assert len(got[0].surrounding) <= facts.SURROUNDING_CHARS
    assert stats["nil"] == 1 and sum(stats.values()) == 2
