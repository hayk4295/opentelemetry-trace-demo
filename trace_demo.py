"""Instrument a local simulated checkout and export standard OTLP/JSON."""
import argparse
from contextlib import contextmanager
from contextvars import ContextVar
import json
from pathlib import Path
import secrets
import sys
import time


class InventoryError(Exception):
    """The simulated cart cannot be fulfilled."""


def span_identifier(width):
    # OTLP reserves the all-zero ID as invalid.
    return f"{1 + secrets.randbelow((1 << (4 * width)) - 1):0{width}x}"


class Recorder:
    def __init__(self):
        self.spans = []
        # Keep Unix timestamps for the export without letting a wall-clock
        # correction reverse the order of spans during this short run.
        self._epoch_anchor = time.time_ns()
        self._tick_anchor = time.monotonic_ns()
        self._current = ContextVar("current_span", default=None)

    def _timestamp(self):
        return str(self._epoch_anchor + time.monotonic_ns() - self._tick_anchor)

    @contextmanager
    def span(self, name):
        parent = self._current.get()
        row = {
            "traceId": parent["traceId"] if parent else span_identifier(32),
            "spanId": span_identifier(16),
            "name": name,
            "kind": 1,  # INTERNAL: the demo never calls another service.
            "startTimeUnixNano": self._timestamp(),
            "attributes": [],
        }
        if parent:
            row["parentSpanId"] = parent["spanId"]
        token = self._current.set(row)
        self.spans.append(row)
        try:
            yield row
        except Exception as exc:
            # Do not put raw exception text or customer data into telemetry.
            row["status"] = {"code": 2}
            row["events"] = [{
                "name": "exception",
                "timeUnixNano": self._timestamp(),
                "attributes": [{"key": "exception.type",
                                "value": {"stringValue": type(exc).__name__}}],
            }]
            raise
        finally:
            row["endTimeUnixNano"] = self._timestamp()
            self._current.reset(token)

    def export(self):
        return {"resourceSpans": [{
            "resource": {"attributes": [
                {"key": "service.name", "value": {"stringValue": "local-checkout"}},
            ]},
            "scopeSpans": [{"scope": {"name": "portfolio.checkout", "version": "1.0.0"},
                            "spans": self.spans}],
        }]}


def attribute(span, key, value):
    span["attributes"].append({"key": key, "value": {"intValue": str(value)}})


def checkout(recorder, quantity):
    with recorder.span("checkout") as order:
        attribute(order, "cart.item_count", quantity)
        with recorder.span("inventory.check") as inventory:
            available = 2
            attribute(inventory, "inventory.available_units", available)
            if quantity > available:
                raise InventoryError()
        with recorder.span("quote.total") as quote:
            total_cents = 450 * quantity
            attribute(quote, "quote.total_cents", total_cents)
        return total_cents


def bounded_quantity(value):
    number = int(value)
    if not 1 <= number <= 100:
        raise argparse.ArgumentTypeError("quantity must be between 1 and 100")
    return number


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--quantity", type=bounded_quantity, default=1)
    parser.add_argument("--output", type=Path,
                        help="Write a new file instead of standard output.")
    args = parser.parse_args(argv)
    recorder = Recorder()
    failed = False
    try:
        checkout(recorder, args.quantity)
    except InventoryError:
        failed = True
    payload = json.dumps(recorder.export(), indent=2) + "\n"
    try:
        if args.output:
            with args.output.open("x", encoding="utf-8") as target:
                target.write(payload)
        else:
            sys.stdout.write(payload)
    except OSError as exc:
        print(f"Could not write export: {exc}", file=sys.stderr)
        return 2
    if failed:
        print("Simulated checkout failed: insufficient inventory; trace exported.",
              file=sys.stderr)
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
