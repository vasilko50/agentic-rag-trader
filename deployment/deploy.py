"""
Deployment script for trading system.
"""

import sys
import shutil
from pathlib import Path
from loguru import logger
import subprocess

sys.path.insert(0, str(Path(__file__).parent.parent))

from orchestrator.config import Config


class DeploymentManager:
    """Manage system deployment."""
    
    def __init__(self, config: Config):
        """Initialize deployment manager."""
        self.config = config
    
    def create_directories(self):
        """Create necessary directories."""
        logger.info("Creating directories...")
        
        directories = [
            "data",
            "logs",
            "reports",
            "data/rag_store",
            "backups"
        ]
        
        for directory in directories:
            Path(directory).mkdir(parents=True, exist_ok=True)
            logger.info(f"  Created: {directory}")
        
        return True
    
    def check_dependencies(self):
        """Check all dependencies are installed."""
        logger.info("Checking dependencies...")
        
        required_packages = [
            "pandas",
            "numpy",
            "sqlalchemy",
            "loguru",
            "pydantic",
            "yaml",
            "streamlit",
            "plotly"
        ]
        
        missing = []
        for package in required_packages:
            try:
                __import__(package)
                logger.info(f"  ✅ {package}")
            except ImportError:
                logger.warning(f"  ❌ {package} missing")
                missing.append(package)
        
        if missing:
            logger.error(f"Missing packages: {', '.join(missing)}")
            logger.info("Install with: pip install -r requirements.txt")
            return False
        
        return True
    
    def setup_database(self):
        """Setup database."""
        logger.info("Setting up database...")
        
        from database.db_manager import DatabaseManager
        
        # DatabaseManager automatically creates tables in __init__
        db_manager = DatabaseManager(
            db_path=self.config.database.path,
            db_type=self.config.database.type
        )
        
        # Health check
        if db_manager.health_check():
            logger.info("  ✅ Database setup complete")
            return True
        else:
            logger.error("  ❌ Database health check failed")
            return False
    
    def initialize_rag_store(self):
        """Initialize RAG store."""
        logger.info("Initializing RAG store...")
        
        try:
            from agentic_rag.rag_store import RAGStore
            from pathlib import Path
            
            rag_store = RAGStore(
                collection_name="trading_knowledge",
                persist_directory="./data/rag_store"
            )
            
            # Load playbooks
            playbook_dir = Path("playbooks")
            if playbook_dir.exists():
                for file in playbook_dir.glob("*.md"):
                    rag_store.add_documents_from_file(file, doc_type="playbook")
                    logger.info(f"  Loaded: {file.name}")
            
            logger.info("  ✅ RAG store initialized")
            return True
        except Exception as e:
            logger.error(f"  ❌ RAG store initialization failed: {e}")
            return False
    
    def verify_config(self):
        """Verify configuration."""
        logger.info("Verifying configuration...")
        
        checks = [
            ("Mode", self.config.mode in ["paper", "live"]),
            ("IB Config", hasattr(self.config, 'ib')),
            ("Risk Config", hasattr(self.config, 'risk')),
            ("Strategy Config", hasattr(self.config, 'strategy')),
            ("Agent Config", hasattr(self.config, 'agent')),
        ]
        
        all_passed = True
        for name, passed in checks:
            if passed:
                logger.info(f"  ✅ {name}")
            else:
                logger.error(f"  ❌ {name}")
                all_passed = False
        
        return all_passed
    
    def run_safety_checklist(self):
        """Run safety checklist."""
        logger.info("Running safety checklist...")
        
        try:
            from testing.safety_checklist import SafetyChecklist
            
            checklist = SafetyChecklist(self.config)
            checks = checklist.run_all_checks()
            
            passed = sum(1 for c in checks if c["passed"])
            total = len(checks)
            
            logger.info(f"  Safety checks: {passed}/{total} passed")
            
            if passed == total:
                logger.info("  ✅ All safety checks passed")
                return True
            else:
                logger.warning("  ⚠️  Some safety checks failed")
                return False
        except Exception as e:
            logger.error(f"  ❌ Safety checklist failed: {e}")
            return False
    
    def deploy(self):
        """Run full deployment."""
        logger.info("="*60)
        logger.info("DEPLOYING TRADING SYSTEM")
        logger.info("="*60)
        
        steps = [
            ("Create directories", self.create_directories),
            ("Check dependencies", self.check_dependencies),
            ("Verify configuration", self.verify_config),
            ("Setup database", self.setup_database),
            ("Initialize RAG store", self.initialize_rag_store),
            ("Run safety checklist", self.run_safety_checklist),
        ]
        
        for step_name, step_func in steps:
            logger.info(f"\n{step_name}...")
            if not step_func():
                logger.error(f"Deployment failed at: {step_name}")
                return False
        
        logger.info("\n" + "="*60)
        logger.info("✅ DEPLOYMENT COMPLETE")
        logger.info("="*60)
        logger.info("\nNext steps:")
        logger.info("1. Review configuration in config.yaml")
        logger.info("2. Start paper trading: python orchestrator/main.py")
        logger.info("3. Monitor dashboard: python examples/run_dashboard.py")
        logger.info("4. Run paper trading for 2+ weeks")
        logger.info("5. Review safety checklist before live trading")
        
        return True


def main():
    """Main deployment function."""
    try:
        config = Config.load_from_file()
        manager = DeploymentManager(config)
        success = manager.deploy()
        return 0 if success else 1
    except Exception as e:
        logger.error(f"Deployment failed: {e}", exc_info=True)
        return 1


if __name__ == "__main__":
    sys.exit(main())

