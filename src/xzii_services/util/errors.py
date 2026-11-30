# SPDX-License-Identifier: GPL-3.0-only
"""The one refusal: something `xs` does not do, or stopped before doing; its text says why.

The command exits 1 on it (cli.EXIT). It is a ValueError because every refusal is an input or a state that is
not acceptable, so code that already guards with `except ValueError` keeps working.
"""


class Refused(ValueError):
    """Something xs does not do, or stopped before doing; the text says why."""


def require(condition, message):
    """Refused with `message` unless `condition` holds."""
    if not condition:
        raise Refused(message)
