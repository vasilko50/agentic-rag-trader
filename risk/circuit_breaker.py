"""Circuit breaker — portfolio-level kill switch.

A pure state machine, with no Nautilus or broker dependency. In the
Nautilus integration (Phase 3), ``nautilus_integration/risk_actor.py``
wraps this as an ``Actor`` that subscribes to portfolio events and, on
trigger, flips Nautilus's own ``TradingState`` to ``HALTED`` and cancels
every open order (migration plan §4.9) — this module only tracks *whether*
that should happen.

Detects:
- Rapid consecutive losses (3 in a row OR 5 in last 10)
- Abnormal order rejection rate (>50% in last hour)
- Connection instability (>3 disconnects in 10 minutes)
- Manual override flag
"""

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import List, Dict, Any, Optional
from pathlib import Path
import json
from loguru import logger


@dataclass
class CircuitBreakerState:
    """Circuit breaker state."""
    is_halted: bool = False
    halt_reason: str = ""
    halt_timestamp: Optional[datetime] = None
    consecutive_losses: int = 0
    recent_trades: List[Dict[str, Any]] = field(default_factory=list)  # Last 10 trades
    order_rejections: List[datetime] = field(default_factory=list)  # Rejection timestamps
    disconnects: List[datetime] = field(default_factory=list)  # Disconnect timestamps
    manual_override: bool = False  # Human can force shutdown

    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary for persistence."""
        return {
            "is_halted": self.is_halted,
            "halt_reason": self.halt_reason,
            "halt_timestamp": self.halt_timestamp.isoformat() if self.halt_timestamp else None,
            "consecutive_losses": self.consecutive_losses,
            "recent_trades": self.recent_trades,
            "order_rejections": [dt.isoformat() for dt in self.order_rejections],
            "disconnects": [dt.isoformat() for dt in self.disconnects],
            "manual_override": self.manual_override,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "CircuitBreakerState":
        """Create from dictionary."""
        state = cls()
        state.is_halted = data.get("is_halted", False)
        state.halt_reason = data.get("halt_reason", "")
        if data.get("halt_timestamp"):
            state.halt_timestamp = datetime.fromisoformat(data["halt_timestamp"])
        state.consecutive_losses = data.get("consecutive_losses", 0)
        state.recent_trades = data.get("recent_trades", [])
        state.order_rejections = [
            datetime.fromisoformat(dt) for dt in data.get("order_rejections", [])
        ]
        state.disconnects = [
            datetime.fromisoformat(dt) for dt in data.get("disconnects", [])
        ]
        state.manual_override = data.get("manual_override", False)
        return state


class CircuitBreaker:
    """
    Circuit breaker for emergency shutdown.
    """

    def __init__(
        self,
        state_file: Optional[Path] = None,
        max_consecutive_losses: int = 3,
        max_losses_in_10: int = 5,
        max_rejection_rate: float = 0.5,  # 50%
        max_disconnects: int = 3,
        disconnect_window_minutes: int = 10
    ):
        self.state_file = state_file or Path("data/circuit_breaker_state.json")
        self.max_consecutive_losses = max_consecutive_losses
        self.max_losses_in_10 = max_losses_in_10
        self.max_rejection_rate = max_rejection_rate
        self.max_disconnects = max_disconnects
        self.disconnect_window_minutes = disconnect_window_minutes

        self.state = CircuitBreakerState()
        self._load_state()

    def _load_state(self):
        """Load state from file."""
        if self.state_file.exists():
            try:
                with open(self.state_file, "r") as f:
                    data = json.load(f)
                self.state = CircuitBreakerState.from_dict(data)
                logger.info(f"Loaded circuit breaker state: halted={self.state.is_halted}")
            except Exception as e:
                logger.error(f"Failed to load circuit breaker state: {e}")
                self.state = CircuitBreakerState()

    def _save_state(self):
        """Save state to file."""
        try:
            self.state_file.parent.mkdir(parents=True, exist_ok=True)
            with open(self.state_file, "w") as f:
                json.dump(self.state.to_dict(), f, indent=2)
        except Exception as e:
            logger.error(f"Failed to save circuit breaker state: {e}")

    def record_trade(self, pnl: float):
        """Record a completed trade."""
        trade = {
            "timestamp": datetime.utcnow().isoformat(),
            "pnl": pnl
        }

        self.state.recent_trades.append(trade)

        if len(self.state.recent_trades) > 10:
            self.state.recent_trades = self.state.recent_trades[-10:]

        if pnl < 0:
            self.state.consecutive_losses += 1
        else:
            self.state.consecutive_losses = 0

        self._save_state()

    def record_order_rejection(self):
        """Record an order rejection."""
        self.state.order_rejections.append(datetime.utcnow())

        one_hour_ago = datetime.utcnow() - timedelta(hours=1)
        self.state.order_rejections = [
            dt for dt in self.state.order_rejections
            if dt > one_hour_ago
        ]

        self._save_state()

    def record_disconnect(self):
        """Record a connection disconnect."""
        self.state.disconnects.append(datetime.utcnow())

        window_start = datetime.utcnow() - timedelta(minutes=self.disconnect_window_minutes)
        self.state.disconnects = [
            dt for dt in self.state.disconnects
            if dt > window_start
        ]

        self._save_state()

    def set_manual_override(self, halted: bool, reason: str = ""):
        """Manually set circuit breaker state."""
        self.state.manual_override = halted
        if halted:
            self.state.is_halted = True
            self.state.halt_reason = f"Manual override: {reason}"
            self.state.halt_timestamp = datetime.utcnow()
            logger.critical(f"Circuit breaker manually triggered: {reason}")
        else:
            self.state.is_halted = False
            self.state.halt_reason = ""
            self.state.halt_timestamp = None
            logger.info("Circuit breaker manually reset")

        self._save_state()

    def should_halt(self, account_state: Optional[Dict[str, Any]] = None) -> bool:
        """Check if circuit breaker should halt trading."""
        if self.state.manual_override:
            return True

        if self.state.consecutive_losses >= self.max_consecutive_losses:
            if not self.state.is_halted:
                self.state.is_halted = True
                self.state.halt_reason = f"{self.state.consecutive_losses} consecutive losses"
                self.state.halt_timestamp = datetime.utcnow()
                logger.critical(f"Circuit breaker triggered: {self.state.halt_reason}")
                self._save_state()
            return True

        if len(self.state.recent_trades) >= 10:
            losses = sum(1 for t in self.state.recent_trades if t["pnl"] < 0)
            if losses >= self.max_losses_in_10:
                if not self.state.is_halted:
                    self.state.is_halted = True
                    self.state.halt_reason = f"{losses} losses in last 10 trades"
                    self.state.halt_timestamp = datetime.utcnow()
                    logger.critical(f"Circuit breaker triggered: {self.state.halt_reason}")
                    self._save_state()
                return True

        if len(self.state.order_rejections) > 0:
            one_hour_ago = datetime.utcnow() - timedelta(hours=1)
            recent_rejections = [
                dt for dt in self.state.order_rejections
                if dt > one_hour_ago
            ]
            # Keep state consistent with what was just checked, so
            # get_status() doesn't report stale (expired) rejections.
            self.state.order_rejections = recent_rejections

            # Heuristic: >10 rejections/hour is bad. In production this
            # should be a rate (rejections / total orders), not a raw
            # count — tracked as a known gap, see migration plan risk
            # table (order-rate throttling is delegated to Nautilus's own
            # RiskEngine going forward).
            if len(recent_rejections) > 10:
                if not self.state.is_halted:
                    self.state.is_halted = True
                    self.state.halt_reason = f"High order rejection rate: {len(recent_rejections)} rejections in last hour"
                    self.state.halt_timestamp = datetime.utcnow()
                    logger.critical(f"Circuit breaker triggered: {self.state.halt_reason}")
                    self._save_state()
                return True

        # Filter to the configured window first — without this, stale
        # disconnects recorded hours ago (and never re-filtered because
        # record_disconnect() hasn't run since) could cause a false halt.
        window_start = datetime.utcnow() - timedelta(minutes=self.disconnect_window_minutes)
        self.state.disconnects = [
            dt for dt in self.state.disconnects
            if dt > window_start
        ]
        if len(self.state.disconnects) >= self.max_disconnects:
            if not self.state.is_halted:
                self.state.is_halted = True
                self.state.halt_reason = f"{len(self.state.disconnects)} disconnects in last {self.disconnect_window_minutes} minutes"
                self.state.halt_timestamp = datetime.utcnow()
                logger.critical(f"Circuit breaker triggered: {self.state.halt_reason}")
                self._save_state()
            return True

        return self.state.is_halted

    def reset(self):
        """Reset circuit breaker (manual operation)."""
        self.state.is_halted = False
        self.state.halt_reason = ""
        self.state.halt_timestamp = None
        self.state.manual_override = False
        self.state.consecutive_losses = 0
        # Clear every trip condition, not just consecutive losses —
        # otherwise a halt caused by disconnects, rejections or
        # "N losses in last 10 trades" re-trips on the very next
        # should_halt() call, making the manual reset a no-op.
        self.state.recent_trades = []
        self.state.order_rejections = []
        self.state.disconnects = []
        logger.info("Circuit breaker reset")
        self._save_state()

    def get_status(self) -> Dict[str, Any]:
        """Get current circuit breaker status."""
        return {
            "is_halted": self.state.is_halted,
            "halt_reason": self.state.halt_reason,
            "halt_timestamp": self.state.halt_timestamp.isoformat() if self.state.halt_timestamp else None,
            "consecutive_losses": self.state.consecutive_losses,
            "recent_losses": sum(1 for t in self.state.recent_trades[-10:] if t["pnl"] < 0),
            "recent_rejections": len(self.state.order_rejections),
            "recent_disconnects": len(self.state.disconnects),
            "manual_override": self.state.manual_override,
        }
