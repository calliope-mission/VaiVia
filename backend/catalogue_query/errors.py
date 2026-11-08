"""Public failure categories shared by arm adapters and execution."""


class Unavailable(RuntimeError):
    pass


class CapabilityGap(ValueError):
    pass
