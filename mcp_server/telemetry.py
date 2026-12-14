"""Shared Sentry SDK 3 configuration. Explicit spans avoid duplicate model spans."""

import os

import sentry_sdk


def configure(release: str, *, before_send_span=None) -> None:
    sentry_sdk.init(
        dsn=os.getenv("SENTRY_DSN") or "",
        environment=os.getenv("SENTRY_ENVIRONMENT", "development"),
        release=release,
        traces_sample_rate=1.0,
        auto_enabling_integrations=False,
        # SDK 3 rejects the old send_default_pii=True option. Opt in to the
        # benchmark messages specifically, without gathering user info or bodies.
        data_collection={
            "gen_ai": {"inputs": True, "outputs": True},
            "user_info": False,
            "http_bodies": [],
            "stack_frame_variables": False,
        },
        before_send_span=before_send_span,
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
