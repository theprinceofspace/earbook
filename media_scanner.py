"""Media scanner for discovering and processing audiobook and ebook files."""

import os
import logging
import re
import asyncio
from pathlib import Path
from typing import List, Dict, Optional, Set
from datetime import datetime

from config import get_config
from database import get_db, close_db, AudiobookRepository, EbookRepository

logger = logging.getLogger(__name__)

class MediaScanner:
    """Scanner for discovering and processing media files."""
    
    # Supported file extensions
    AUDIOBOOK_EXTENSIONS = {'.m4b', '.mp3', '.m4a'}
    EBOOK_EXTENSIONS = {'.epub', '.EPUB'}  # Add uppercase variant
    
    def __init__(self):
        self.config = get_config()
    
    def scan_audiobooks(self) -> List[Dict]:
        """Scan audiobook directory and return discovered files."""
        logger.info(f"Scanning audiobooks in: {self.config.audiobook_path}")
        
        if not os.path.exists(self.config.audiobook_path):
            logger.warning(f"Audiobook path does not exist: {self.config.audiobook_path}")
            return []
        
        discovered_files = []
        audiobook_path = Path(self.config.audiobook_path)
        
        # Recursively scan directory
        for file_path in self._scan_directory_recursive(audiobook_path, self.AUDIOBOOK_EXTENSIONS):
            try:
                file_info = self._get_audiobook_file_info(file_path)
                if file_info:
                    discovered_files.append(file_info)
                    logger.debug(f"Discovered audiobook: {file_info['title']} by {file_info['author']}")
            except Exception as e:
                logger.error(f"Error processing audiobook file {file_path}: {e}")
                continue
        
        logger.info(f"Discovered {len(discovered_files)} audiobook files")
        return discovered_files
    
    def scan_ebooks(self) -> List[Dict]:
        """Scan ebook directory and return discovered files."""
        logger.info(f"Scanning ebooks in: {self.config.ebook_path}")
        
        if not os.path.exists(self.config.ebook_path):
            logger.error(f"Ebook path does not exist: {self.config.ebook_path}")
            return []
        
        # Check if directory is readable
        try:
            os.listdir(self.config.ebook_path)
        except PermissionError:
            logger.error(f"Permission denied accessing ebook path: {self.config.ebook_path}")
            return []
        except Exception as e:
            logger.error(f"Error accessing ebook path {self.config.ebook_path}: {e}")
            return []
        
        discovered_files = []
        ebook_path = Path(self.config.ebook_path)
        
        # Log directory contents for debugging
        try:
            all_files = list(ebook_path.rglob("*"))
            logger.info(f"Found {len(all_files)} total files/directories in ebook path")
            
            epub_files = list(ebook_path.rglob("*.epub"))
            logger.info(f"Found {len(epub_files)} .epub files in ebook path")
            
            if epub_files:
                for epub_file in epub_files[:5]:  # Log first 5 for debugging
                    logger.info(f"Found .epub file: {epub_file}")
        except Exception as e:
            logger.error(f"Error listing ebook directory contents: {e}")
        
        # Recursively scan directory
        for file_path in self._scan_directory_recursive(ebook_path, self.EBOOK_EXTENSIONS):
            try:
                file_info = self._get_ebook_file_info(file_path)
                if file_info:
                    discovered_files.append(file_info)
                    logger.info(f"Discovered ebook: {file_info['title']} by {file_info['author']}")
            except Exception as e:
                logger.error(f"Error processing ebook file {file_path}: {e}")
                continue
        
        logger.info(f"Discovered {len(discovered_files)} ebook files")
        return discovered_files
    
    def _scan_directory_recursive(self, directory: Path, extensions: Set[str]) -> List[Path]:
        """Recursively scan directory for files with specified extensions."""
        discovered_files = []
        
        try:
            # Use os.walk for more reliable recursive scanning
            for root, dirs, files in os.walk(directory):
                for file in files:
                    file_path = Path(root) / file
                    # Check extension case-insensitively
                    if file_path.suffix.lower() in {ext.lower() for ext in extensions}:
                        discovered_files.append(file_path)
                        logger.debug(f"Found matching file: {file_path}")
        except Exception as e:
            logger.error(f"Error scanning directory {directory}: {e}")
        
        return discovered_files
    
    def _get_audiobook_file_info(self, file_path: Path) -> Optional[Dict]:
        """Extract basic file information for audiobook."""
        try:
            stat = file_path.stat()
            
            # Extract title, author, and year from filename
            title, author, year = self._parse_filename(file_path.stem)
            
            file_info = {
                'file_path': str(file_path),
                'title': title,
                'author': author,
                'file_size': stat.st_size,
                'format': file_path.suffix.lower(),
                'modified_time': datetime.fromtimestamp(stat.st_mtime),
                'file_created_at': datetime.fromtimestamp(stat.st_mtime)  # Use modification time as creation time
            }
            
            # Add year if found
            if year:
                file_info['year'] = year
            
            # Extract metadata including duration
            try:
                from metadata_extractor import get_metadata_extractor
                metadata_extractor = get_metadata_extractor()
                metadata = metadata_extractor.extract_audiobook_metadata(str(file_path))
                
                if metadata:
                    # Update with extracted metadata
                    if metadata.get('title'):
                        file_info['title'] = self._sanitize_text(metadata['title'])
                    if metadata.get('author'):
                        file_info['author'] = self._sanitize_text(metadata['author'])
                    if metadata.get('duration'):
                        file_info['duration'] = metadata['duration']
                    if metadata.get('description'):
                        file_info['description'] = metadata['description']
                    if metadata.get('year'):
                        file_info['year'] = metadata['year']
                    if metadata.get('series'):
                        file_info['series'] = self._sanitize_text(metadata['series'])
                    if metadata.get('series_number'):
                        file_info['series_number'] = metadata['series_number']
                        
                    logger.debug(f"Extracted metadata for {file_path}: duration={metadata.get('duration')}s, series={metadata.get('series')}")
                        
            except Exception as e:
                logger.warning(f"Could not extract metadata for {file_path}: {e}")
                # Continue with basic file info

            # No author in the tags or the name: use the top folder (Author/Book/file.m4b)
            if not file_info.get('author'):
                try:
                    rel = file_path.relative_to(self.config.audiobook_path)
                    if len(rel.parts) >= 2:
                        file_info['author'] = self._sanitize_text(rel.parts[0])
                except ValueError:
                    pass

            return file_info
            
        except Exception as e:
            logger.error(f"Error getting file info for {file_path}: {e}")
            return None
    
    def _get_ebook_file_info(self, file_path: Path) -> Optional[Dict]:
        """Extract basic file information for ebook."""
        try:
            stat = file_path.stat()
            
            # Extract title, author, and year from filename
            title, author, year = self._parse_filename(file_path.stem)
            
            file_info = {
                'file_path': str(file_path),
                'title': title,
                'author': author,
                'file_size': stat.st_size,
                'format': file_path.suffix.lower().replace('.', ''),  # Remove dot for ebooks
                'modified_time': datetime.fromtimestamp(stat.st_mtime)
            }
            
            # Add year if found
            if year:
                file_info['year'] = year
            
            # Extract metadata for EPUB files
            if file_path.suffix.lower() == '.epub':
                try:
                    from metadata_extractor import get_metadata_extractor
                    metadata_extractor = get_metadata_extractor()
                    metadata = metadata_extractor.extract_ebook_metadata(str(file_path))
                    
                    if metadata:
                        # Update with extracted metadata
                        if metadata.get('title'):
                            file_info['title'] = self._sanitize_text(metadata['title'])
                        if metadata.get('author'):
                            file_info['author'] = self._sanitize_text(metadata['author'])
                        if metadata.get('description'):
                            file_info['description'] = metadata['description']
                            
                        logger.debug(f"Extracted EPUB metadata for {file_path}: title={metadata.get('title')}")
                            
                except Exception as e:
                    logger.warning(f"Could not extract EPUB metadata for {file_path}: {e}")
                    # Continue with basic file info
            
            return file_info
            
        except Exception as e:
            logger.error(f"Error getting file info for {file_path}: {e}")
            return None
    
    def _parse_filename(self, filename: str) -> tuple[str, str, Optional[int]]:
        """Parse title, author, and year from filename.
        
        Expected formats:
        - "Series # - Title - Author (Year)"
        - "Title - Author (Year)" 
        - "Title - Author"
        - "Title"
        
        Returns: (title, author, year)
        """
        
        # Sanitize filename first - remove problematic characters
        filename = self._sanitize_text(filename)
        
        # Extract publication year in parentheses if present
        year = None
        year_match = re.search(r'\((\d{4})\)', filename)
        if year_match:
            year = int(year_match.group(1))
            filename = re.sub(r'\s*\(\d{4}\)\s*', '', filename)
        
        # Check for series format: "Series # - Title - Author"
        series_match = re.match(r'^(.+?)\s+\d+\s*-\s*(.+?)\s*-\s*(.+)$', filename)
        if series_match:
            series, title, author = series_match.groups()
            return self._sanitize_text(title.strip()), self._sanitize_text(author.strip()), year
        
        # Try "Title - Author" format
        if ' - ' in filename:
            parts = filename.split(' - ')
            if len(parts) >= 2:
                title = parts[0].strip()
                author = parts[1].strip()
                return self._sanitize_text(title), self._sanitize_text(author), year
        
        # Try "Title by Author" format
        if ' by ' in filename:
            parts = filename.rsplit(' by ', 1)
            if len(parts) == 2:
                title = parts[0].strip()
                author = parts[1].strip()
                return self._sanitize_text(title), self._sanitize_text(author), year
        
        # Default: use filename as title, no author
        return self._sanitize_text(filename.strip()), "", year
    
    def _sanitize_text(self, text: str) -> str:
        """Sanitize text for RSS feed compatibility.
        
        Removes or replaces problematic characters that can break RSS feeds.
        """
        if not text:
            return ""
        
        # Replace problematic characters
        replacements = {
            ',': ' -',           # Commas to dashes
            ';': ' -',           # Semicolons to dashes
            ':': ' -',           # Colons to dashes (except in time formats)
            '"': "'",            # Double quotes to single quotes
            '"': "'",            # Smart double quotes to single quotes
            '"': "'",            # Smart double quotes to single quotes
            ''': "'",            # Smart single quotes to regular single quotes
            ''': "'",            # Smart single quotes to regular single quotes
            '&': 'and',          # Ampersands to 'and'
            '<': '(',            # Less than to parenthesis
            '>': ')',            # Greater than to parenthesis
            '|': '-',            # Pipes to dashes
            '\\': '-',           # Backslashes to dashes
            '/': '-',            # Forward slashes to dashes
            '*': '',             # Remove asterisks
            '?': '',             # Remove question marks
            '#': '',             # Remove hash symbols
            '%': '',             # Remove percent symbols
            '@': 'at',           # At symbols to 'at'
            '+': 'plus',         # Plus symbols to 'plus'
            '=': '',             # Remove equals signs
            '[': '(',            # Square brackets to parentheses
            ']': ')',            # Square brackets to parentheses
            '{': '(',            # Curly brackets to parentheses
            '}': ')',            # Curly brackets to parentheses
            '…': '...',          # Ellipsis to three dots
            '–': '-',            # En dash to regular dash
            '—': '-',            # Em dash to regular dash
        }
        
        # Apply replacements
        sanitized = text
        for old_char, new_char in replacements.items():
            sanitized = sanitized.replace(old_char, new_char)
        
        # Remove any remaining control characters and non-printable characters
        sanitized = re.sub(r'[\x00-\x1f\x7f-\x9f]', '', sanitized)
        
        # Clean up multiple spaces and dashes
        sanitized = re.sub(r'\s+', ' ', sanitized)  # Multiple spaces to single space
        sanitized = re.sub(r'-+', '-', sanitized)   # Multiple dashes to single dash
        
        # Clean up leading/trailing spaces and dashes
        sanitized = sanitized.strip(' -')
        
        # Ensure we don't return empty strings
        if not sanitized:
            return "Unknown"
        
        return sanitized
    
    def update_database(self) -> None:
        """Update database with discovered files."""
        logger.info("Updating database with discovered files")
        
        db = get_db()
        try:
            # Update audiobooks
            audiobook_repo = AudiobookRepository(db)
            discovered_audiobooks = self.scan_audiobooks()
            
            for file_info in discovered_audiobooks:
                existing = audiobook_repo.get_by_path(file_info['file_path'])
                
                if existing:
                    # Update existing record if file was modified
                    if existing.updated_at < file_info['modified_time']:
                        update_data = {
                            'title': file_info['title'],
                            'author': file_info['author'],
                            'file_size': file_info['file_size']
                        }
                        # file_created_at is the "date added" and is set once on create.
                        # Never overwrite it here, or feed order shifts on every rescan.
                        # Add optional metadata fields
                        if 'duration' in file_info:
                            update_data['duration'] = file_info['duration']
                        if 'description' in file_info:
                            update_data['description'] = file_info['description']
                        if 'year' in file_info:
                            update_data['year'] = file_info['year']
                        if 'series' in file_info:
                            update_data['series'] = file_info['series']
                        if 'series_number' in file_info:
                            update_data['series_number'] = file_info['series_number']
                            
                        audiobook_repo.update(existing, update_data)
                        logger.debug(f"Updated audiobook: {file_info['title']}")
                else:
                    # Create new record
                    audiobook_data = {
                        'file_path': file_info['file_path'],
                        'title': file_info['title'],
                        'author': file_info['author'],
                        'file_size': file_info['file_size'],
                        # Date added = first time Earbook saw the file, not file mtime
                        'file_created_at': datetime.utcnow()
                    }
                    # Add optional metadata fields
                    if 'duration' in file_info:
                        audiobook_data['duration'] = file_info['duration']
                    if 'description' in file_info:
                        audiobook_data['description'] = file_info['description']
                    if 'year' in file_info:
                        audiobook_data['year'] = file_info['year']
                    if 'series' in file_info:
                        audiobook_data['series'] = file_info['series']
                    if 'series_number' in file_info:
                        audiobook_data['series_number'] = file_info['series_number']
                        
                    audiobook_repo.create(audiobook_data)
                    logger.debug(f"Added new audiobook: {file_info['title']}")
            
            # Update ebooks
            ebook_repo = EbookRepository(db)
            discovered_ebooks = self.scan_ebooks()
            
            for file_info in discovered_ebooks:
                existing = ebook_repo.get_by_path(file_info['file_path'])
                
                if existing:
                    # Update existing record if file was modified
                    if existing.updated_at < file_info['modified_time']:
                        update_data = {
                            'title': file_info['title'],
                            'author': file_info['author'],
                            'file_size': file_info['file_size'],
                            'format': file_info['format']
                        }
                        # Add optional metadata fields
                        if 'description' in file_info:
                            update_data['description'] = file_info['description']
                        if 'year' in file_info:
                            update_data['year'] = file_info['year']
                            
                        ebook_repo.update(existing, update_data)
                        logger.debug(f"Updated ebook: {file_info['title']}")
                else:
                    # Create new record
                    ebook_data = {
                        'file_path': file_info['file_path'],
                        'title': file_info['title'],
                        'author': file_info['author'],
                        'file_size': file_info['file_size'],
                        'format': file_info['format']
                    }
                    # Add optional metadata fields
                    if 'description' in file_info:
                        ebook_data['description'] = file_info['description']
                    if 'year' in file_info:
                        ebook_data['year'] = file_info['year']
                        
                    ebook_repo.create(ebook_data)
                    logger.debug(f"Added new ebook: {file_info['title']}")
            
            # Clean up deleted files
            self._cleanup_deleted_files(audiobook_repo, ebook_repo)
            
            logger.info("Database update completed")
            
            # Automatic description enhancement disabled - can be triggered manually from dashboard
            # try:
            #     asyncio.create_task(self._enhance_audiobook_descriptions_async())
            # except Exception as e:
            #     logger.warning(f"Could not start description enhancement: {e}")
            
        except Exception as e:
            logger.error(f"Error updating database: {e}")
            raise
        finally:
            close_db(db)
    
    def _cleanup_deleted_files(self, audiobook_repo: AudiobookRepository, ebook_repo: EbookRepository) -> None:
        """Remove database entries for files that no longer exist."""
        
        def _dir_ready(path: str) -> bool:
            try:
                return os.path.isdir(path) and any(True for _ in os.scandir(path))
            except OSError:
                return False
        
        # Check audiobooks (skip if the media dir is missing/empty, e.g. volume not mounted yet)
        if _dir_ready(self.config.audiobook_path):
            all_audiobooks = audiobook_repo.get_all()
            for audiobook in all_audiobooks:
                if not os.path.exists(audiobook.file_path):
                    logger.info(f"Removing deleted audiobook: {audiobook.title}")
                    audiobook_repo.delete(audiobook)
        else:
            logger.warning("Audiobook path missing or empty, skipping audiobook cleanup")
        
        # Check ebooks
        if _dir_ready(self.config.ebook_path):
            all_ebooks = ebook_repo.get_all()
            for ebook in all_ebooks:
                if not os.path.exists(ebook.file_path):
                    logger.info(f"Removing deleted ebook: {ebook.title}")
                    ebook_repo.delete(ebook)
        else:
            logger.warning("Ebook path missing or empty, skipping ebook cleanup")
    
    def get_supported_audiobook_extensions(self) -> Set[str]:
        """Get supported audiobook file extensions."""
        return self.AUDIOBOOK_EXTENSIONS.copy()
    
    def get_supported_ebook_extensions(self) -> Set[str]:
        """Get supported ebook file extensions."""
        return self.EBOOK_EXTENSIONS.copy()
    
    def is_supported_audiobook_file(self, file_path: str) -> bool:
        """Check if file is a supported audiobook format."""
        return Path(file_path).suffix.lower() in self.AUDIOBOOK_EXTENSIONS
    
    def is_supported_ebook_file(self, file_path: str) -> bool:
        """Check if file is a supported ebook format."""
        return Path(file_path).suffix.lower() in self.EBOOK_EXTENSIONS
    
    async def _enhance_audiobook_descriptions_async(self):
        """Enhance audiobook descriptions asynchronously."""
        try:
            from description_enhancer import get_description_enhancer
            
            enhancer = get_description_enhancer()
            logger.info("Starting background description enhancement for audiobooks")
            
            # Run enhancement in background
            stats = await enhancer.enhance_audiobook_descriptions()
            
            if stats['enhanced'] > 0:
                logger.info(f"Enhanced descriptions for {stats['enhanced']} audiobooks")
            else:
                logger.debug("No audiobook descriptions were enhanced")
                
        except ImportError:
            logger.debug("Description enhancer not available")
        except Exception as e:
            logger.error(f"Error during background description enhancement: {e}")
    
    async def enhance_descriptions_for_new_files(self, new_audiobook_paths: List[str]):
        """Enhance descriptions for specific new audiobook files."""
        try:
            from description_enhancer import get_description_enhancer
            
            if not new_audiobook_paths:
                return
            
            enhancer = get_description_enhancer()
            logger.info(f"Enhancing descriptions for {len(new_audiobook_paths)} new audiobooks")
            
            stats = await enhancer.enhance_audiobook_descriptions(new_audiobook_paths)
            
            if stats['enhanced'] > 0:
                logger.info(f"Enhanced descriptions for {stats['enhanced']} new audiobooks")
                
        except ImportError:
            logger.debug("Description enhancer not available")
        except Exception as e:
            logger.error(f"Error enhancing descriptions for new files: {e}")


# Global scanner instance
_scanner: Optional[MediaScanner] = None

def get_media_scanner() -> MediaScanner:
    """Get the global media scanner instance."""
    global _scanner
    if _scanner is None:
        _scanner = MediaScanner()
    return _scanner