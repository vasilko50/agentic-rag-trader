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

    def test_reset_after_losses_in_10_does_not_retrip(self, circuit_breaker_factory):
        """Regression: reset() only cleared consecutive_losses, so a halt
        caused by 'N losses in last 10 trades' re-tripped on the very
        next should_halt() call."""
        cb = circuit_breaker_factory(max_losses_in_10=5, max_consecutive_losses=100)

        # 7 losses in the last 10, interleaved with wins so the
        # consecutive-losses trigger can't be the one that fires
        for pnl in [-100, -100, 100, -100, -100, 100, -100, -100, 100, -100]:
            cb.record_trade(pnl)
        assert cb.should_halt() is True
        assert "losses in last 10" in cb.state.halt_reason

        cb.reset()
        assert cb.should_halt() is False
        assert cb.state.is_halted is False

    def test_reset_after_disconnect_halt_does_not_retrip(self, circuit_breaker_factory):
        """Regression: reset() left state.disconnects populated, so a
        disconnect-caused halt re-tripped immediately after reset."""
        cb = circuit_breaker_factory(max_disconnects=3)

        for _ in range(3):
            cb.record_disconnect()
        assert cb.should_halt() is True

        cb.reset()
        assert cb.should_halt() is False

    def test_reset_after_rejection_halt_does_not_retrip(self, circuit_breaker_factory):
        """Regression: reset() left state.order_rejections populated."""
        cb = circuit_breaker_factory()

        for _ in range(11):
            cb.record_order_rejection()
        assert cb.should_halt() is True

        cb.reset()
        assert cb.should_halt() is False

    def test_stale_disconnects_do_not_cause_false_halt(self, circuit_breaker_factory):
        """Regression: should_halt() compared the raw disconnect list
        without filtering to the configured window, so disconnects
        recorded long ago (never re-filtered because record_disconnect()
        hadn't run since) caused a false halt."""
        from datetime import datetime, timedelta

        cb = circuit_breaker_factory(max_disconnects=3, disconnect_window_minutes=10)

        stale = datetime.utcnow() - timedelta(minutes=30)
        cb.state.disconnects = [stale, stale, stale]

        assert cb.should_halt() is False
        assert cb.state.disconnects == []

    def test_should_halt_prunes_expired_rejections_from_state(self, circuit_breaker_factory):
        """Regression: should_halt() filtered rejections locally but left
        the stale list in state, so get_status() reported expired counts."""
        from datetime import datetime, timedelta

        cb = circuit_breaker_factory()

        stale = datetime.utcnow() - timedelta(hours=2)
        cb.state.order_rejections = [stale] * 12

        assert cb.should_halt() is False
        assert cb.get_status()["recent_rejections"] == 0
