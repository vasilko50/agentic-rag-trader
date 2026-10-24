"""Market Regime Detector - classifies the current market regime.

Unchanged in spirit from the original ``regime_detector.py``: LLM-based
with a heuristic fallback, cached for N minutes. No Nautilus dependency —
``nautilus_integration/strategy.py`` feeds it plain market/bar data.
"""

from typing import Dict, Any, Optional
from datetime import datetime, timedelta
from dataclasses import dataclass
from loguru import logger

from agentic.llm_client import http_client
from core.enums import MarketRegime

try:
    from openai import AsyncOpenAI
    OPENAI_AVAILABLE = True
except ImportError:
    OPENAI_AVAILABLE = False


@dataclass
class RegimeDetection:
    """Market regime detection result."""
    regime: MarketRegime
    confidence: float  # 0-1
    reasoning: str
    timestamp: datetime
    cache_until: datetime  # When this detection expires


class RegimeDetector:
    """
    Detects market regime using LLM + technical indicators.
    Caches results to avoid repeated LLM calls.
    """

    def __init__(
        self,
        cache_duration_minutes: int = 15,
        api_key: Optional[str] = None,
        model: str = "gpt-4-turbo-preview"
    ):
        self.cache_duration_minutes = cache_duration_minutes
        self.model = model
        self.cached_regime: Optional[RegimeDetection] = None

        if OPENAI_AVAILABLE:
            # Explicit transport — see agentic/llm_client.http_client.
            self.client = AsyncOpenAI(api_key=api_key, http_client=http_client(async_=True)) if api_key else None
        else:
            self.client = None
            logger.warning("OpenAI not available - regime detector will use simple heuristics")

    async def detect_regime(
        self,
        market_data: Dict[str, Any],
        historical_data: Optional[list] = None
    ) -> RegimeDetection:
        if self.cached_regime:
            if datetime.utcnow() < self.cached_regime.cache_until:
                logger.debug("Using cached regime detection")
                return self.cached_regime
            else:
                self.cached_regime = None

        if not self.client or not OPENAI_AVAILABLE:
            return self._heuristic_detection(market_data, historical_data)

        try:
            regime = await self._llm_detect_regime(market_data, historical_data)
            self.cached_regime = regime
            return regime
        except Exception as e:
            logger.error(f"LLM regime detection failed: {e}, using heuristic")
            return self._heuristic_detection(market_data, historical_data)

    def _heuristic_detection(
        self,
        market_data: Dict[str, Any],
        historical_data: Optional[list]
    ) -> RegimeDetection:
        vix = market_data.get("vix", 20)
        price_change = market_data.get("price_change_pct", 0)
        volume = market_data.get("volume", 0)
        avg_volume = market_data.get("avg_volume", volume)

        if vix is None:
            vix = 20
        if price_change is None:
            price_change = 0
        if volume is None:
            volume = 0
        if avg_volume is None:
            avg_volume = volume

        trend = 0
        if historical_data and len(historical_data) >= 20:
            closes = [bar.get("close", 0) for bar in historical_data[-20:]]
            if len(closes) >= 2 and closes[0] and closes[0] > 0:
                trend = (closes[-1] - closes[0]) / closes[0] * 100

        if vix > 30:
            regime = MarketRegime.RANGE_BOUND_HIGH_VOL
            reasoning = f"High volatility (VIX={vix:.1f})"
        elif vix < 15:
            if abs(trend) > 2:
                regime = MarketRegime.TRENDING_BULLISH if trend > 0 else MarketRegime.TRENDING_BEARISH
                reasoning = f"Low volatility with clear trend ({trend:+.1f}%)"
            else:
                regime = MarketRegime.RANGE_BOUND_LOW_VOL
                reasoning = f"Low volatility, range-bound (VIX={vix:.1f})"
        elif abs(price_change) > 3:
            regime = MarketRegime.NEWS_DRIVEN
            reasoning = f"Large price move ({price_change:+.1f}%) suggests news-driven"
        elif volume < avg_volume * 0.5:
            regime = MarketRegime.ILLIQUID
            reasoning = f"Low volume ({volume/avg_volume*100:.0f}% of average)"
        elif abs(trend) > 1:
            regime = MarketRegime.TRENDING_BULLISH if trend > 0 else MarketRegime.TRENDING_BEARISH
            reasoning = f"Trending market ({trend:+.1f}%)"
        else:
            regime = MarketRegime.RANGE_BOUND_LOW_VOL
            reasoning = "Range-bound market"

        cache_until = datetime.utcnow() + timedelta(minutes=self.cache_duration_minutes)

        return RegimeDetection(
            regime=regime,
            confidence=0.7,
            reasoning=reasoning,
            timestamp=datetime.utcnow(),
            cache_until=cache_until
        )

    async def _llm_detect_regime(
        self,
        market_data: Dict[str, Any],
        historical_data: Optional[list]
    ) -> RegimeDetection:
        if not self.client:
            raise RuntimeError("LLM client not available")

        prompt = self._build_regime_prompt(market_data, historical_data)

        response = await self.client.chat.completions.create(
            model=self.model,
            messages=[
                {
                    "role": "system",
                    "content": """You are a market regime classifier. Analyze market data and classify the current regime.

Possible regimes:
- trending_bullish: Clear upward trend
- trending_bearish: Clear downward trend
- range_bound_low_vol: Sideways movement, low volatility
- range_bound_high_vol: Sideways movement, high volatility
- news_driven: Large moves driven by news/events
- illiquid: Low volume, difficult to trade

Respond with JSON:
{
    "regime": "one of the regimes above",
    "confidence": 0.0-1.0,
    "reasoning": "brief explanation"
}"""
                },
                {"role": "user", "content": prompt}
            ],
            temperature=0.1,
            max_tokens=200,
            response_format={"type": "json_object"}
        )

        import json
        content = response.choices[0].message.content
        data = json.loads(content)

        try:
            regime = MarketRegime(data.get("regime", "range_bound_low_vol"))
        except ValueError:
            regime = MarketRegime.RANGE_BOUND_LOW_VOL
        confidence = float(data.get("confidence", 0.7))
        reasoning = data.get("reasoning", "LLM classification")

        cache_until = datetime.utcnow() + timedelta(minutes=self.cache_duration_minutes)

        return RegimeDetection(
            regime=regime,
            confidence=confidence,
            reasoning=reasoning,
            timestamp=datetime.utcnow(),
            cache_until=cache_until
        )

    def _build_regime_prompt(
        self,
        market_data: Dict[str, Any],
        historical_data: Optional[list]
    ) -> str:
        parts = [
            "Market Data:",
            f"Current Price: ${market_data.get('price', 0):.2f}",
            f"VIX: {market_data.get('vix', 20):.1f}",
            f"Volume: {market_data.get('volume', 0):,}",
        ]

        if historical_data and len(historical_data) >= 20:
            closes = [bar.get("close", 0) for bar in historical_data[-20:]]
            if closes:
                price_change = (closes[-1] - closes[0]) / closes[0] * 100
                parts.append(f"20-period price change: {price_change:+.2f}%")

        return "\n".join(parts)

    def clear_cache(self):
        self.cached_regime = None
        logger.info("Regime detection cache cleared")
