"""Unit tests for the circuit breaker state machine."""

import pytest

from risk.circuit_breaker import CircuitBreaker


class TestCircuitBreaker:
    @pytest.fixture
    def circuit_breaker_factory(self, tmp_path):
        def _create(**kwargs):
            state_file = tmp_path / "circuit_breaker_state.json"
            return CircuitBreaker(state_file=state_file, **kwargs)
        return _create

    def test_consecutive_losses_trigger(self, circuit_breaker_factory):
        cb = circuit_breaker_factory(max_consecutive_losses=3)

        cb.record_trade(-100)
        cb.record_trade(-200)
        cb.record_trade(-150)

        assert cb.should_halt() is True
        assert cb.state.is_halted is True
        assert "consecutive losses" in cb.state.halt_reason

    def test_losses_in_10_trigger(self, circuit_breaker_factory):
        cb = circuit_breaker_factory(max_losses_in_10=5)

        for _ in range(5):
            cb.record_trade(-100)
        for _ in range(5):
            cb.record_trade(100)

        cb.record_trade(-100)  # now 6 losses in the last 10

        assert cb.should_halt() is True

    def test_manual_override(self, circuit_breaker_factory):
        cb = circuit_breaker_factory()

        cb.set_manual_override(True, "Manual shutdown")
        assert cb.should_halt() is True
        assert cb.state.manual_override is True

        cb.set_manual_override(False)
        assert cb.state.manual_override is False
        assert cb.state.is_halted is False
        assert cb.should_halt() is False

    def test_reset(self, circuit_breaker_factory):
        cb = circuit_breaker_factory()

        cb.record_trade(-100)
        cb.record_trade(-200)
        cb.record_trade(-150)

        assert cb.should_halt() is True

        cb.reset()
        assert cb.state.is_halted is False
        assert cb.state.manual_override is False
