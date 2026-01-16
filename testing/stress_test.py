"""
Stress testing for trading system.
Tests resilience under various failure scenarios.
"""

import asyncio
import random
from datetime import datetime
from typing import Dict, Any
from loguru import logger
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from orchestrator.config import Config
from database.db_manager import DatabaseManager
from ib_layer.ib_client import IBClient
from risk_engine.circuit_breaker import CircuitBreaker
from agentic_rag.agent import TradingAgent
from agentic_rag.context_builder import ContextBuilder
from agentic_rag.rag_store import RAGStore
from strategy.signal import Signal


class StressTester:
    """Stress test the trading system."""
    
    def __init__(self, config: Config):
        """Initialize stress tester."""
        self.config = config
        self.results = {
            "connection_drops": 0,
            "llm_timeouts": 0,
            "rapid_moves": 0,
            "errors": []
        }
    
    async def test_connection_drops(self, ib_client: IBClient):
        """Test handling of connection drops."""
        logger.info("Testing connection drop handling...")
        
        try:
            # Simulate connection drop
            if hasattr(ib_client, 'disconnect'):
                await ib_client.disconnect()
            
            # Try to reconnect
            if hasattr(ib_client, 'connect'):
                success = await ib_client.connect()
                if success:
                    logger.info("✅ Connection recovery successful")
                    return True
                else:
                    logger.error("❌ Connection recovery failed")
                    self.results["errors"].append("Connection recovery failed")
                    return False
        except Exception as e:
            logger.error(f"❌ Connection drop test failed: {e}")
            self.results["errors"].append(f"Connection drop: {e}")
            return False
    
    async def test_llm_timeout(self, agent: TradingAgent):
        """Test LLM timeout handling."""
        logger.info("Testing LLM timeout handling...")
        
        try:
            from strategy.signal import Signal
            from datetime import datetime
            
            # Create a test signal
            signal = Signal(
                symbol="SPY",
                direction="LONG",
                entry_price=100.0,
                stop_loss=95.0,
                take_profit=110.0,
                size=100,
                confidence=0.8,
                reason="Stress test",
                timestamp=datetime.utcnow(),
                strategy_name="test",
                risk_reward_ratio=0,
                max_loss_dollars=0,
                entry_conditions={}
            )
            
            # Force timeout by using very short timeout
            original_timeout = agent.timeout_seconds
            agent.timeout_seconds = 0.001  # 1ms timeout
            
            try:
                decision = await agent.decide(signal, {}, {})
                # Should fallback to rule engine
                if decision.llm_model == "fallback_rule_engine":
                    logger.info("✅ LLM timeout handled correctly (fallback used)")
                    agent.timeout_seconds = original_timeout
                    return True
                else:
                    logger.warning("⚠️ LLM timeout but fallback not used")
                    agent.timeout_seconds = original_timeout
                    return False
            except asyncio.TimeoutError:
                logger.info("✅ LLM timeout caught correctly")
                agent.timeout_seconds = original_timeout
                return True
        except Exception as e:
            logger.error(f"❌ LLM timeout test failed: {e}")
            self.results["errors"].append(f"LLM timeout: {e}")
            return False
    
    async def test_rapid_market_moves(self, risk_checker, circuit_breaker):
        """Test handling of rapid market moves."""
        logger.info("Testing rapid market move handling...")
        
        try:
            # Simulate rapid losses
            for i in range(5):
                account_state = {
                    "equity": 100000 - (i * 1000),
                    "daily_pnl": -i * 1000,
                    "positions": {}
                }
                
                # Check if circuit breaker triggers
                if circuit_breaker.should_halt(account_state):
                    logger.info(f"✅ Circuit breaker triggered after {i+1} losses")
                    return True
            
            logger.warning("⚠️ Circuit breaker did not trigger")
            return False
        except Exception as e:
            logger.error(f"❌ Rapid market move test failed: {e}")
            self.results["errors"].append(f"Rapid moves: {e}")
            return False
    
    async def test_database_failures(self, db_manager: DatabaseManager):
        """Test database failure handling."""
        logger.info("Testing database failure handling...")
        
        try:
            # Test health check
            health = db_manager.health_check()
            if health:
                logger.info("✅ Database health check passed")
                return True
            else:
                logger.error("❌ Database health check failed")
                return False
        except Exception as e:
            logger.error(f"❌ Database test failed: {e}")
            self.results["errors"].append(f"Database: {e}")
            return False
    
    async def test_rate_limiting(self, agent: TradingAgent):
        """Test rate limiting."""
        logger.info("Testing rate limiting...")
        
        try:
            # Fill up rate limit
            for _ in range(25):  # More than max (20)
                agent._record_call()
            
            # Should be at limit
            if not agent._check_rate_limit():
                logger.info("✅ Rate limiting working correctly")
                return True
            else:
                logger.warning("⚠️ Rate limiting not working")
                return False
        except Exception as e:
            logger.error(f"❌ Rate limiting test failed: {e}")
            self.results["errors"].append(f"Rate limiting: {e}")
            return False
    
    async def run_all_tests(self):
        """Run all stress tests."""
        logger.info("="*60)
        logger.info("STRESS TESTING TRADING SYSTEM")
        logger.info("="*60)
        
        # Initialize components
        try:
            db_manager = DatabaseManager(
                db_path=self.config.database.path,
                db_type=self.config.database.type
            )
            
            ib_client = IBClient(
                host=self.config.ib.host,
                port=self.config.get_ib_port(),
                client_id=self.config.ib.client_id,
                paper_trading=True
            )
            
            from risk_engine.risk_limits import RiskLimits
            from risk_engine.risk_checker import RiskChecker
            risk_limits = RiskLimits.from_config(self.config.risk)
            risk_checker = RiskChecker(risk_limits)
            circuit_breaker = CircuitBreaker()
            
            rag_store = RAGStore(persist_directory="./data/rag_store")
            context_builder = ContextBuilder(rag_store=rag_store, db_manager=db_manager)
            agent = TradingAgent(context_builder=context_builder)
            
        except Exception as e:
            logger.error(f"Failed to initialize components: {e}")
            return False
        
        # Run tests
        tests = [
            ("Database Failures", self.test_database_failures(db_manager)),
            ("Connection Drops", self.test_connection_drops(ib_client)),
            ("LLM Timeout", self.test_llm_timeout(agent)),
            ("Rapid Market Moves", self.test_rapid_market_moves(risk_checker, circuit_breaker)),
            ("Rate Limiting", self.test_rate_limiting(agent)),
        ]
        
        results = {}
        for test_name, test_coro in tests:
            try:
                result = await test_coro
                results[test_name] = result
            except Exception as e:
                logger.error(f"Test {test_name} crashed: {e}")
                results[test_name] = False
        
        # Print summary
        logger.info("="*60)
        logger.info("STRESS TEST RESULTS")
        logger.info("="*60)
        
        for test_name, result in results.items():
            status = "✅ PASS" if result else "❌ FAIL"
            logger.info(f"{test_name}: {status}")
        
        passed = sum(1 for r in results.values() if r)
        total = len(results)
        logger.info(f"\nTotal: {passed}/{total} tests passed")
        
        if self.results["errors"]:
            logger.warning(f"\nErrors encountered: {len(self.results['errors'])}")
            for error in self.results["errors"]:
                logger.warning(f"  - {error}")
        
        return passed == total


async def main():
    """Main stress test function."""
    try:
        config = Config.load_from_file()
        tester = StressTester(config)
        success = await tester.run_all_tests()
        return 0 if success else 1
    except Exception as e:
        logger.error(f"Stress test failed: {e}", exc_info=True)
        return 1


if __name__ == "__main__":
    exit_code = asyncio.run(main())
    sys.exit(exit_code)

