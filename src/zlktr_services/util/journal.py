# SPDX-License-Identifier: MIT
"""The journal: one line of JSON for each thing `xs` did or refused, in the store.

Appended with one write a line, so lines from commands running at once do not mix.
"""
import contextlib
import json
import os
import time

from zlktr_services.util.errors import Refused
from zlktr_services.util.store import store, who

NAME = 'journal.jsonl'


def record(verb, **fields):
    """Append one entry: when, who, the verb, then what the caller gives. Returns the entry."""
    entry = {'at': time.strftime('%Y-%m-%dT%H:%M:%S%z'), 'who': who(), 'verb': verb, **fields}
    line = (json.dumps(entry, sort_keys=True) + '\n').encode()
    fd = os.open(store() / NAME, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
    try:
        os.write(fd, line)
    finally:
        os.close(fd)
    return entry


def failed(verb, **fields):
    """The entry for something that failed. A journal that cannot be written is passed over: what is said is the failure."""
    with contextlib.suppress(OSError, Refused):
        record(verb, **fields)


def last(verbs, **fields):
    """The newest entry with one of `verbs` and these `fields`, or None."""
    path = store() / NAME
    if not path.is_file():
        return None
    for line in reversed(path.read_text().splitlines()):
        if any(json.dumps(verb) in line for verb in verbs):
            entry = json.loads(line)
            if entry['verb'] in verbs and all(entry.get(key) == value for key, value in fields.items()):
                return entry
    return None


def tail(count):
    """The last `count` entries, oldest first."""
    path = store() / NAME
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text().splitlines()[-count:]]
