"""Run with a PyPy built from this checkout: pypy example_spans.py."""

import time
import _vmprof


def calculate():
    value = 0
    until = time.time() + 0.5
    while time.time() < until:
        for i in range(10000):
            value = (value + i) % 1000003
    return value


def prepare():
    until = time.time() + 0.25
    while time.time() < until:
        sorted(range(10000), reverse=True)


with open('spans.vmprof', 'wb') as output:
    # fileno, interval in seconds, memory, lines, native, real_time
    _vmprof.enable(output.fileno(), 0.001, 0, 0, 0, 1)
    try:
        span_id = _vmprof.start_span('Preparation')
        prepare()
        _vmprof.stop_span(span_id)
        span_id = _vmprof.start_span('Calculation')
        calculate()
        _vmprof.stop_span(span_id)
    finally:
        _vmprof.disable()

print('Profile written to spans.vmprof')
