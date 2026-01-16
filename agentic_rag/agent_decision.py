"""
Agent decision data structure.
"""

from dataclasses import dataclass
from typing import Literal, List, Optional
from datetime import datetime


@dataclass
class AgentDecision:
    """
    LLM agent decision on a trading signal.
    """
    status: Literal["APPROVE", "REJECT", "DOWNGRADE"]
    size_multiplier: float  # 0.0 to 1.0 (for DOWNGRADE)
    reasoning: str
    confidence: float  # 0-1
    warnings: List[str]
    timestamp: Optional[datetime] = None
    llm_model: Optional[str] = None
    tokens_used: Optional[int] = None
    latency_ms: Optional[int] = None
    
    def __post_init__(self):
        """Set defaults."""
        if self.timestamp is None:
            from datetime import datetime
            self.timestamp = datetime.utcnow()
        
        # Validate size_multiplier
        if self.status == "APPROVE":
            self.size_multiplier = 1.0
        elif self.status == "REJECT":
            self.size_multiplier = 0.0
        else:  # DOWNGRADE
            self.size_multiplier = max(0.0, min(1.0, self.size_multiplier))
        
        # Validate confidence
        self.confidence = max(0.0, min(1.0, self.confidence))
    
    def to_dict(self) -> dict:
        """Convert to dictionary."""
        return {
            "status": self.status,
            "size_multiplier": self.size_multiplier,
            "reasoning": self.reasoning,
            "confidence": self.confidence,
            "warnings": self.warnings,
            "timestamp": self.timestamp.isoformat() if self.timestamp else None,
            "llm_model": self.llm_model,
            "tokens_used": self.tokens_used,
            "latency_ms": self.latency_ms
        }
    
    @classmethod
    def from_dict(cls, data: dict) -> "AgentDecision":
        """Create from dictionary."""
        if isinstance(data.get("timestamp"), str):
            from datetime import datetime
            data["timestamp"] = datetime.fromisoformat(data["timestamp"])
        
        return cls(**data)

