from .base import Bar, MarketData


def get_provider(ctx) -> MarketData:
    name = ctx.settings["data"]["provider"]
    if name == "yahoo":
        from .yahoo import YahooData
        return YahooData(cache_dir=ctx.paths.cache)
    raise NotImplementedError(f"data provider '{name}' not implemented (see pm/data/base.py)")


__all__ = ["Bar", "MarketData", "get_provider"]
