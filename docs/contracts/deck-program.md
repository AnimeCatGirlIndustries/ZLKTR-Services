# A development build of the deck program

Status: Built.

Source: `src/zlktr_services/delivery/program.py`.

`xs deck` runs a build of the deck program on the unit now, in a few seconds and with no new kernel.
For a change to the program alone.

## Implements

None.

## Interfaces

```sh
xs deck FILE
xs deck --back      # the image's own again
```

The unit must run a development image: the supervisor reads `/run/deck.path` only with `dev` on the
kernel's command line. The file is a 32-bit ARM executable.

## Behaviour

The program goes to `/tmp/xs-deck/deck`, checked there, and its path into `/run/deck.path`, written
beside it and renamed, so a start never reads half of it. Then the running one is asked to stop
(SIGTERM), and the supervisor starts it again, as it does any that was asked to stop
([its contract](../../../zlktr-xz/docs/components/supervisor/spec/README.md)). `xs` then looks that
the program that runs is the one named, and refuses otherwise.

Both places are RAM, so the next start runs the image's own.

## Limits and budgets

20 s for the program to be started again. One that the supervisor has given up is not, by
spec:system/what-the-unit-starts#given-up "One that fails five times within 60 s is not started
again": a replacement start or a new start begins again.

## How it is checked

`tests/unit/xs/test_program.py`. Nothing in `tests/emulator/` runs it.

## Open

None.
