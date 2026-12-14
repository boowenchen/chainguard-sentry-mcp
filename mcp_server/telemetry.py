"""Shared Sentry SDK 3 configuration. Explicit spans avoid duplicate model spans."""

import os

import sentry_sdk


def configure(release: str) -> None:
    sentry_sdk.init(
        dsn=os.getenv("SENTRY_DSN") or "",
        environment=os.getenv("SENTRY_ENVIRONMENT", "development"),
        release=release,
        traces_sample_rate=1.0,
        auto_enabling_integrations=False,
        data_collection={"gen_ai": {"inputs": False, "outputs": False}},
    )


def trace_headers() -> dict[str, str]:
    return {
        key: value
        for key, value in (
            ("sentry-trace", sentry_sdk.get_traceparent()),
            ("baggage", sentry_sdk.get_baggage()),
        )
        if value
    }
