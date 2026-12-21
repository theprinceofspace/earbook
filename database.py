"""Database models and initialization for the audiobook RSS system."""

import os
import logging
from datetime import datetime
from typing import Optional, List
from sqlalchemy import event, create_engine, Column, Integer, String, DateTime, Text, Boolean
from sqlalchemy.orm import sessionmaker, Session, declarative_base

from config import get_config

logger = logging.getLogger(__name__)

Base = declarative_base()

class Audiobook(Base):
    """Audiobook model for storing audiobook metadata."""
    
    __tablename__ = "audiobooks"
    
    id = Column(Integer, primary_key=True, index=True)
    file_path = Column(String, unique=True, nullable=False, index=True)
    title = Column(String, nullable=True)
    author = Column(String, nullable=True)
    description = Column(Text, nullable=True)
    duration = Column(Integer, nullable=True)  # seconds
    file_size = Column(Integer, nullable=True)
    cover_art_path = Column(String, nullable=True)
    year = Column(Integer, nullable=True)  # publication year
    series = Column(String, nullable=True)  # series name
    series_number = Column(Integer, nullable=True)  # series number
    created_at = Column(DateTime, default=datetime.utcnow)  # Database scan date
    file_created_at = Column(DateTime, nullable=True)  # Actual file creation/modification date
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    
    def __repr__(self):
        return f"<Audiobook(id={self.id}, title='{self.title}', author='{self.author}')>"


class Ebook(Base):
    """Ebook model for storing ebook metadata."""
    
    __tablename__ = "ebooks"
    
    id = Column(Integer, primary_key=True, index=True)
    file_path = Column(String, unique=True, nullable=False, index=True)
    title = Column(String, nullable=True)
    author = Column(String, nullable=True)
    description = Column(Text, nullable=True)
    format = Column(String, nullable=True)  # epub, pdf, mobi
    file_size = Column(Integer, nullable=True)
    cover_path = Column(String, nullable=True)
    year = Column(Integer, nullable=True)  # publication year
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    
    def __repr__(self):
        return f"<Ebook(id={self.id}, title='{self.title}', author='{self.author}', format='{self.format}')>"


# Database engine and session
engine = None
SessionLocal = None

def get_database_url() -> str:
    """Get the database URL from configuration."""
    config = get_config()
    db_path = os.path.join(config.data_path, 'earbook.db')
    os.makedirs(config.data_path, exist_ok=True)
    return f"sqlite:///{db_path}"

def create_database_engine():
    """Create the database engine."""
    global engine, SessionLocal
    
    database_url = get_database_url()
    logger.info(f"Connecting to database: {database_url}")
    
    # One connection per thread (the default pool), with WAL so the background scanner,
    # cover finder and web requests can read and write at the same time.
    engine = create_engine(
        database_url,
        connect_args={"check_same_thread": False, "timeout": 30},
        echo=False
    )

    @event.listens_for(engine, "connect")
    def _sqlite_pragmas(conn, _):
        cur = conn.cursor()
        cur.execute("PRAGMA journal_mode=WAL")
        cur.execute("PRAGMA synchronous=NORMAL")
        cur.close()
    
    SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    
    return engine

async def init_database():
    """Initialize the database and create tables."""
    if engine is None:
        create_database_engine()
    
    logger.info("Creating database tables")
    Base.metadata.create_all(bind=engine)
    logger.info("Database initialization complete")

def get_db() -> Session:
    """Get a database session."""
    if SessionLocal is None:
        create_database_engine()
    
    db = SessionLocal()
    try:
        return db
    except Exception:
        db.close()
        raise

def close_db(db: Session):
    """Close a database session."""
    db.close()

# Database operations
class AudiobookRepository:
    """Repository for audiobook database operations."""
    
    def __init__(self, db: Session):
        self.db = db
    
    def get_by_path(self, file_path: str) -> Optional[Audiobook]:
        """Get audiobook by file path."""
        return self.db.query(Audiobook).filter(Audiobook.file_path == file_path).first()
    
    def get_all(self) -> List[Audiobook]:
        """Get all audiobooks ordered by file creation date (newest first) for RSS feed."""
        return self.db.query(Audiobook).order_by(
            Audiobook.file_created_at.desc().nullslast(),
            Audiobook.created_at.desc(),
            Audiobook.id.desc()
        ).all()
    
    def create(self, audiobook_data: dict) -> Audiobook:
        """Create a new audiobook record."""
        audiobook = Audiobook(**audiobook_data)
        self.db.add(audiobook)
        self.db.commit()
        self.db.refresh(audiobook)
        return audiobook
    
    def update(self, audiobook: Audiobook, update_data: dict) -> Audiobook:
        """Update an audiobook record."""
        for key, value in update_data.items():
            setattr(audiobook, key, value)
        audiobook.updated_at = datetime.utcnow()
        self.db.commit()
        self.db.refresh(audiobook)
        return audiobook
    
    def delete(self, audiobook: Audiobook):
        """Delete an audiobook record."""
        self.db.delete(audiobook)
        self.db.commit()


class EbookRepository:
    """Repository for ebook database operations."""
    
    def __init__(self, db: Session):
        self.db = db
    
    def get_by_path(self, file_path: str) -> Optional[Ebook]:
        """Get ebook by file path."""
        return self.db.query(Ebook).filter(Ebook.file_path == file_path).first()
    
    def get_all(self) -> List[Ebook]:
        """Get all ebooks."""
        return self.db.query(Ebook).order_by(Ebook.title, Ebook.author).all()
    
    def create(self, ebook_data: dict) -> Ebook:
        """Create a new ebook record."""
        ebook = Ebook(**ebook_data)
        self.db.add(ebook)
        self.db.commit()
        self.db.refresh(ebook)
        return ebook
    
    def update(self, ebook: Ebook, update_data: dict) -> Ebook:
        """Update an ebook record."""
        for key, value in update_data.items():
            setattr(ebook, key, value)
        ebook.updated_at = datetime.utcnow()
        self.db.commit()
        self.db.refresh(ebook)
        return ebook
    
    def delete(self, ebook: Ebook):
        """Delete an ebook record."""
        self.db.delete(ebook)
        self.db.commit()


class DatabaseManager:
    """Unified database manager for all operations."""
    
    def __init__(self):
        # Don't create a persistent connection, create fresh ones for each operation
        pass
    
    def _get_db_session(self):
        """Get a fresh database session."""
        return get_db()
    
    def _close_db_session(self, db):
        """Close a database session."""
        close_db(db)
    
    # Audiobook methods
    def get_all_audiobooks(self) -> List[Audiobook]:
        """Get all audiobooks."""
        db = self._get_db_session()
        try:
            audiobooks = AudiobookRepository(db)
            return audiobooks.get_all()
        finally:
            self._close_db_session(db)
    
    def get_audiobook_by_path(self, file_path: str) -> Optional[Audiobook]:
        """Get audiobook by file path."""
        db = self._get_db_session()
        try:
            audiobooks = AudiobookRepository(db)
            return audiobooks.get_by_path(file_path)
        finally:
            self._close_db_session(db)
    
    def get_audiobook_by_id(self, audiobook_id: int) -> Optional[Audiobook]:
        """Get audiobook by ID."""
        db = self._get_db_session()
        try:
            return db.query(Audiobook).filter(Audiobook.id == audiobook_id).first()
        finally:
            self._close_db_session(db)
    
    def add_audiobook(self, audiobook_data: dict) -> Audiobook:
        """Add a new audiobook."""
        db = self._get_db_session()
        try:
            audiobooks = AudiobookRepository(db)
            return audiobooks.create(audiobook_data)
        finally:
            self._close_db_session(db)
    
    def update_audiobook(self, audiobook: Audiobook, update_data: dict) -> Audiobook:
        """Update an audiobook."""
        db = self._get_db_session()
        try:
            audiobooks = AudiobookRepository(db)
            return audiobooks.update(audiobook, update_data)
        finally:
            self._close_db_session(db)
    
    def delete_audiobook(self, audiobook: Audiobook):
        """Delete an audiobook."""
        db = self._get_db_session()
        try:
            audiobooks = AudiobookRepository(db)
            audiobooks.delete(audiobook)
        finally:
            self._close_db_session(db)
    
    def update_audiobook_description(self, audiobook_id: int, description: str):
        """Update description for a specific audiobook."""
        db = self._get_db_session()
        try:
            audiobook = db.query(Audiobook).filter(Audiobook.id == audiobook_id).first()
            if audiobook:
                audiobook.description = description
                db.commit()
                logger.debug(f"Updated description for audiobook ID {audiobook_id}")
            else:
                logger.warning(f"Audiobook ID {audiobook_id} not found for description update")
        except Exception as e:
            db.rollback()
            logger.error(f"Error updating audiobook description: {e}")
            raise
        finally:
            self._close_db_session(db)
    
    # Ebook methods
    def get_all_ebooks(self) -> List[Ebook]:
        """Get all ebooks."""
        db = self._get_db_session()
        try:
            ebooks = EbookRepository(db)
            return ebooks.get_all()
        finally:
            self._close_db_session(db)
    
    def get_ebook_by_path(self, file_path: str) -> Optional[Ebook]:
        """Get ebook by file path."""
        db = self._get_db_session()
        try:
            ebooks = EbookRepository(db)
            return ebooks.get_by_path(file_path)
        finally:
            self._close_db_session(db)
    
    def get_ebook_by_id(self, ebook_id: int) -> Optional[Ebook]:
        """Get ebook by ID."""
        db = self._get_db_session()
        try:
            return db.query(Ebook).filter(Ebook.id == ebook_id).first()
        finally:
            self._close_db_session(db)
    
    def add_ebook(self, ebook_data: dict) -> Ebook:
        """Add a new ebook."""
        db = self._get_db_session()
        try:
            ebooks = EbookRepository(db)
            return ebooks.create(ebook_data)
        finally:
            self._close_db_session(db)
    
    def update_ebook(self, ebook: Ebook, update_data: dict) -> Ebook:
        """Update an ebook."""
        db = self._get_db_session()
        try:
            ebooks = EbookRepository(db)
            return ebooks.update(ebook, update_data)
        finally:
            self._close_db_session(db)
    
    def delete_ebook(self, ebook: Ebook):
        """Delete an ebook."""
        db = self._get_db_session()
        try:
            ebooks = EbookRepository(db)
            ebooks.delete(ebook)
        finally:
            self._close_db_session(db)


# Global database manager instance
_database_manager = None

def get_database() -> DatabaseManager:
    """Get the global database manager instance."""
    global _database_manager
    if _database_manager is None:
        _database_manager = DatabaseManager()
    return _database_manager


def migrate_existing_audiobooks():
    """Populate file_created_at for existing audiobooks that don't have it."""
    import os
    from pathlib import Path
    
    logger.info("Starting migration to populate file_created_at for existing audiobooks")
    
    db = get_db()
    try:
        # Get audiobooks without file_created_at
        audiobooks = db.query(Audiobook).filter(Audiobook.file_created_at.is_(None)).all()
        
        if not audiobooks:
            logger.info("No audiobooks need migration")
            return
        
        logger.info(f"Found {len(audiobooks)} audiobooks to migrate")
        
        updated_count = 0
        error_count = 0
        
        for audiobook in audiobooks:
            try:
                file_path = Path(audiobook.file_path)
                if file_path.exists():
                    stat = file_path.stat()
                    audiobook.file_created_at = datetime.fromtimestamp(stat.st_mtime)
                    updated_count += 1
                else:
                    logger.warning(f"File not found for migration: {audiobook.file_path}")
                    error_count += 1
            except Exception as e:
                logger.warning(f"Could not update file date for {audiobook.file_path}: {e}")
                error_count += 1
                continue
        
        # Commit all changes
        db.commit()
        logger.info(f"Migration completed: {updated_count} updated, {error_count} errors")
        
    except Exception as e:
        db.rollback()
        logger.error(f"Migration failed: {e}")
        raise
    finally:
        close_db(db)