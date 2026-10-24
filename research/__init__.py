"""Pandas-only research harness: data panels, forecast rules, a daily
portfolio simulator and the metrics pre-registered tests are judged on.

Deliberately independent of NautilusTrader (runs where its native
extensions can't load) and of the live strategy code — see
docs/RESEARCH_WORKFLOW.md for how it fits with pre-registration.
"""
