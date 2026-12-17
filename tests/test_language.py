from backroom.embed import HashEmbedder
from backroom.flows import Flow, parse_flow
from backroom.nl import IntentIndex, interpret
from backroom.search import paginate


def _pair(flows=None):
    flows = flows or []
    return IntentIndex(HashEmbedder(), flows), flows


def test_empty_text_browses():
    intents, flows = _pair()
    reading = interpret("   ", intents, flows)
    assert reading.intent == "browse"


def test_under_a_dollar_keeps_the_noun():
    intents, flows = _pair()
    reading = interpret("hex bolts under $1", intents, flows)
    assert reading.max_price == 1
    assert "bolt" in reading.text


def test_reorder_paraphrase_is_low_stock():
    intents, flows = _pair()
    reading = interpret("which stock needs a reorder soon", intents, flows)
    assert reading.intent == "low_stock"
    assert reading.text == ""


def test_help_and_cancel_are_exact():
    intents, flows = _pair()
    assert interpret("help", intents, flows).intent == "help"
    assert interpret("cancel", intents, flows).intent == "cancel"


def test_start_cycle_count_selects_that_flow():
    flow = parse_flow('flow cycle_count "Cycle count"\n  say "Hello"\n')
    intents, flows = _pair([flow])
    reading = interpret("begin the cycle count", intents, flows)
    assert reading.intent == "flow"
    assert reading.flow_name == "cycle_count"


def test_embedding_puts_a_fastener_near_a_bolt():
    model = HashEmbedder()
    fastener, bolt, hose = model.embed(["fastener", "hex bolt 1/4 zinc", "garden hose 50 ft"])
    assert float(fastener @ bolt) > float(fastener @ hose)


def test_parse_flow_rejects_an_open_quote():
    from backroom.flows import FlowError
    import pytest

    with pytest.raises(FlowError):
        parse_flow('flow cycle_count "Cycle count\n  show\n')


def test_programmable_flow_header():
    flow = parse_flow(
        '\n'.join(
            [
                'flow receive_note "Receiving note"',
                '  ask sku "Stock number"',
                "  find sku",
                "  show",
            ]
        )
    )
    assert isinstance(flow, Flow)
    assert [step.op for step in flow.steps] == ["ask", "find", "show"]


def test_pagination_clamps():
    rows, page, pages, total = paginate(list(range(45)), 1)
    assert rows == list(range(40, 45))
    assert (page, pages, total) == (1, 2, 45)
    _rows, page, _pages, _total = paginate(list(range(45)), 9)
    assert page == 1
