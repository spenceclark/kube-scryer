"""What a run cost, in US dollars at list prices."""

from datetime import UTC, datetime

from genai_prices import Usage as PricedUsage
from genai_prices import calc_price

from kubescryer.storage import Run


def estimated_cost(run: Run) -> float | None:
    """The price of a run stored before costs were recorded; None when it is not known.

    Newer runs carry the sum of their requests' prices. This works from the run's totals, which is
    the same thing for a model with one price per token, whatever the size of the prompt.
    """
    if run.usage is None:
        return None
    provider, _, model = run.model.partition(":")
    u = run.usage
    try:
        price = calc_price(
            PricedUsage(
                input_tokens=u.input_tokens,  # includes the cached tokens
                cache_read_tokens=u.cache_read_tokens,
                cache_write_tokens=u.cache_write_tokens,
                output_tokens=u.output_tokens,
            ),
            model,
            provider_id=provider,
            genai_request_timestamp=datetime.fromtimestamp(run.started_at, UTC),
        )
    except LookupError, ValueError:
        return None
    return float(price.total_price)
