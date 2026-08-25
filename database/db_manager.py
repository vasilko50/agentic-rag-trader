"""
Database manager for connection and session management.
"""

from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker, Session
from pathlib import Path
from typing import Optional
from contextlib import contextmanager

from database.schema import Base, create_tables


class DatabaseManager:
    """Manages database connections and sessions."""
    
    def __init__(self, db_path: str, db_type: str = "sqlite"):
        """
        Initialize database manager.
        
        Args:
            db_path: Path to database file
            db_type: Database type ("sqlite" or "postgresql")
        """
        self.db_path = db_path
        self.db_type = db_type
        
        # Create directory if it doesn't exist
        if db_type == "sqlite":
            db_path_obj = Path(db_path)
            db_path_obj.parent.mkdir(parents=True, exist_ok=True)
            # Normalize path for cross-platform compatibility
            # Convert to absolute path and use forward slashes for SQLAlchemy
            normalized_path = db_path_obj.resolve().as_posix()
            self.connection_string = f"sqlite:///{normalized_path}"
        elif db_type == "postgresql":
            self.connection_string = db_path  # Should be full connection string
        else:
            raise ValueError(f"Unsupported database type: {db_type}")
        
        self.engine = create_engine(
            self.connection_string,
            echo=False,  # Set to True for SQL debugging
            connect_args={"check_same_thread": False} if db_type == "sqlite" else {}
        )
        
        if db_type == "sqlite":
            # WAL + a real busy timeout: the paper runner points every
            # strategy AND the dashboard at one shared audit DB, so
            # concurrent writers/readers are the normal case now. In the
            # default rollback-journal mode a reading dashboard blocks a
            # writing strategy ("database is locked"), which would drop
            # audit rows — the one thing this DB exists to prevent.
            @event.listens_for(self.engine, "connect")
            def _set_sqlite_pragmas(dbapi_connection, _record):
                cursor = dbapi_connection.cursor()
                cursor.execute("PRAGMA journal_mode=WAL")
                cursor.execute("PRAGMA busy_timeout=5000")
                cursor.execute("PRAGMA synchronous=NORMAL")
                cursor.close()

        self.SessionLocal = sessionmaker(
            bind=self.engine,
            autocommit=False,
            autoflush=False
        )
        
        # Create tables
        create_tables(self.engine)
    
    @contextmanager
    def get_session(self) -> Session:
        """
        Get a database session context manager.
        
        Usage:
            with db_manager.get_session() as session:
                # Use session
                pass
        """
        session = self.SessionLocal()
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()
    
    def get_session_direct(self) -> Session:
        """
        Get a database session (caller must close it).
        
        Returns:
            SQLAlchemy session
        """
        return self.SessionLocal()
    
    def health_check(self) -> bool:
        """
        Check if database is accessible.
        
        Returns:
            True if database is accessible, False otherwise
        """
        try:
            from sqlalchemy import text
            with self.get_session() as session:
                result = session.execute(text("SELECT 1")).scalar()
                return result == 1
        except Exception:
            return False

