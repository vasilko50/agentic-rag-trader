"""Agentic RAG decision layer — the project's actual differentiator.

Kept deliberately independent of both NautilusTrader and the old SQL
schema: it consumes plain ``core`` types and dicts, and the
``nautilus_integration`` layer is responsible for feeding it whatever
broker/portfolio/trade-history data it needs.
"""
