"""kstack-hub: render and sign kstack-apply bundles on the hub side."""


class HubError(Exception):
    """A renderer input or signing step was rejected. Messages never carry key material."""
