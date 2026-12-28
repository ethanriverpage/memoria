"""Tests for database connection utilities."""

import os
import sqlite3
import tempfile
from pathlib import Path
from unittest.mock import patch

# Import module to reset global state
import viewer.db.connection as connection_module


class TestGetDbPath:
    """Tests for get_db_path function."""
    
    def test_get_db_path_returns_path(self):
        """Test that get_db_path returns a Path object."""
        # Reset global state
        connection_module._DATABASE_PATH = None
        
        path = connection_module.get_db_path()
        
        assert isinstance(path, Path)
    
    def test_get_db_path_default_is_messages_db(self):
        """Test default path is messages.db."""
        # Reset global state and clear env var
        connection_module._DATABASE_PATH = None
        
        with patch.dict(os.environ, {}, clear=True):
            if 'DATABASE_PATH' in os.environ:
                del os.environ['DATABASE_PATH']
            
            # Reset again after clearing env
            connection_module._DATABASE_PATH = None
            path = connection_module.get_db_path()
            
            assert path.name == "messages.db"


class TestInitDatabase:
    """Tests for init_database function."""
    
    def test_init_database_creates_tables(self):
        """Test that init_database creates expected tables."""
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "test.db"
            
            # Reset global state
            connection_module._DATABASE_PATH = None
            
            connection_module.init_database(db_path)
            
            # Check tables exist
            conn = sqlite3.connect(db_path)
            conn.row_factory = sqlite3.Row
            cursor = conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
            tables = {row['name'] for row in cursor.fetchall()}
            conn.close()
            
            # Core tables should exist
            assert 'contacts' in tables
            assert 'contact_identities' in tables
            assert 'conversations' in tables
            assert 'messages' in tables
            assert 'attachments' in tables
    
    def test_init_database_idempotent(self):
        """Test that init_database can be called multiple times."""
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "test.db"
            
            # Reset global state
            connection_module._DATABASE_PATH = None
            
            # Call twice - should not raise
            connection_module.init_database(db_path)
            connection_module.init_database(db_path)
            
            # Tables should still exist
            conn = sqlite3.connect(db_path)
            conn.row_factory = sqlite3.Row
            cursor = conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
            tables = {row['name'] for row in cursor.fetchall()}
            conn.close()
            
            assert 'messages' in tables


class TestGetConnection:
    """Tests for get_connection context manager."""
    
    def test_get_connection_returns_connection(self):
        """Test that get_connection returns a valid connection."""
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "test.db"
            
            # Reset and initialize
            connection_module._DATABASE_PATH = None
            connection_module.init_database(db_path)
            
            with connection_module.get_connection() as conn:
                # Should be able to execute queries
                result = conn.execute("SELECT 1 as val")
                row = result.fetchone()
                
                assert row['val'] == 1
    
    def test_get_connection_has_row_factory(self):
        """Test that connection uses row factory for dict-like access."""
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "test.db"
            
            # Reset and initialize
            connection_module._DATABASE_PATH = None
            connection_module.init_database(db_path)
            
            with connection_module.get_connection() as conn:
                result = conn.execute("SELECT 1 as val, 2 as num")
                row = result.fetchone()
                
                # Should support dict-like access
                assert row['val'] == 1
                assert row['num'] == 2


class TestGetTransaction:
    """Tests for get_transaction context manager."""
    
    def test_get_transaction_commits_on_success(self):
        """Test that transaction commits on success."""
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "test.db"
            
            # Reset and initialize
            connection_module._DATABASE_PATH = None
            connection_module.init_database(db_path)
            
            # Insert using transaction
            with connection_module.get_transaction() as conn:
                conn.execute(
                    "INSERT INTO contacts (id, display_name) VALUES (?, ?)",
                    ("test-id", "Test Contact")
                )
            
            # Verify data persisted
            with connection_module.get_connection() as conn:
                row = conn.execute(
                    "SELECT display_name FROM contacts WHERE id = ?",
                    ("test-id",)
                ).fetchone()
                
                assert row['display_name'] == "Test Contact"
    
    def test_get_transaction_rollbacks_on_error(self):
        """Test that transaction rolls back on error."""
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "test.db"
            
            # Reset and initialize
            connection_module._DATABASE_PATH = None
            connection_module.init_database(db_path)
            
            # Try to insert with error
            try:
                with connection_module.get_transaction() as conn:
                    conn.execute(
                        "INSERT INTO contacts (id, display_name) VALUES (?, ?)",
                        ("rollback-test", "Should Rollback")
                    )
                    raise ValueError("Force rollback")
            except ValueError:
                pass
            
            # Verify data was not persisted
            with connection_module.get_connection() as conn:
                row = conn.execute(
                    "SELECT display_name FROM contacts WHERE id = ?",
                    ("rollback-test",)
                ).fetchone()
                
                assert row is None
