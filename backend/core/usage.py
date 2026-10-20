"""Token usage for one OpenAI call or turn, filled by whoever makes the call.

The caller owns the record and passes it in, so concurrent requests sharing
one client can never read each other's counts.
"""

from dataclasses import dataclass


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
