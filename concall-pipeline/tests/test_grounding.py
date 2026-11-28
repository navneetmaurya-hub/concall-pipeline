from app.summarize.grounding import norm, numbers_in, numbers_supported, quote_supported, unsupported_numbers

SRC = "Revenue grew to Rs 4,500 crore, up 12% year on year. EBITDA margin was 18.5%."


def test_numbers():
    nums = numbers_in(SRC)
    assert {"4500", "12", "18.5"} <= nums
    assert numbers_supported("Rs 4,500 crore", nums)
    assert not numbers_supported("Rs 4,800 crore", nums)
    assert unsupported_numbers("margin 19% and revenue 12%", nums) == ["19"]


def test_quotes():
    s = norm(SRC)
    assert quote_supported("Revenue grew to Rs 4,500 crore, up 12% year on year", s)
    assert quote_supported("Revenue grew to Rs 4500 crore up 12 percent year on year", s)  # fuzzy
    assert not quote_supported("Revenue collapsed by half because of the lockdown in Mars", s)
