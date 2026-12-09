from .base import Broker


def get_broker(ctx, provider=None, now=None) -> Broker:
    if ctx.settings.get("mode", "paper") == "paper":
        from .paper import PaperBroker
        return PaperBroker(ctx, provider=provider, now=now)
    from .live import LiveBroker
    return LiveBroker(ctx, provider=provider, now=now)


__all__ = ["Broker", "get_broker"]
