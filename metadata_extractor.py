"""Metadata extraction for audiobook and ebook files."""

import os
import logging
from pathlib import Path
from typing import Optional, Dict, Any
import hashlib

try:
    from mutagen import File as MutagenFile
    from mutagen.id3 import ID3NoHeaderError
    MUTAGEN_AVAILABLE = True
except ImportError:
    MUTAGEN_AVAILABLE = False
    logging.warning("Mutagen not available - metadata extraction will be limited")

from config import get_config

logger = logging.getLogger(__name__)

class MetadataExtractor:
    """Extract metadata from audio and ebook files."""
    
    def __init__(self):
        self.config = get_config()
        
        if not MUTAGEN_AVAILABLE:
            logger.warning("Mutagen library not available - audio metadata extraction disabled")
    
    def extract_audiobook_metadata(self, file_path: str) -> Dict[str, Any]:
        """Extract metadata from audiobook file."""
        
        metadata = {
            'title': None,
            'author': None,
            'description': None,
            'duration': None,
            'series': None,
            'series_number': None,
            'year': None
        }
        
        if not os.path.exists(file_path):
            logger.error(f"File not found: {file_path}")
            return metadata
        
        try:
            # Try to extract metadata using Mutagen
            if MUTAGEN_AVAILABLE:
                metadata.update(self._extract_mutagen_metadata(file_path))
            
            # Fallback to filename parsing if no metadata found
            if not metadata['title'] or not metadata['author']:
                filename_data = self._parse_filename_metadata_enhanced(Path(file_path).stem)
                if not metadata['title']:
                    metadata['title'] = filename_data['title']
                if not metadata['author']:
                    metadata['author'] = filename_data['author']
                if not metadata['series']:
                    metadata['series'] = filename_data['series']
                if not metadata['series_number']:
                    metadata['series_number'] = filename_data['series_number']
                if not metadata['year']:
                    metadata['year'] = filename_data['year']
            
            logger.debug(f"Extracted metadata for {file_path}: {metadata}")
            
        except Exception as e:
            logger.error(f"Error extracting metadata from {file_path}: {e}")
            # Fallback to filename parsing
            filename_data = self._parse_filename_metadata_enhanced(Path(file_path).stem)
            metadata['title'] = filename_data['title']
            metadata['author'] = filename_data['author']
            metadata['series'] = filename_data['series']
            metadata['series_number'] = filename_data['series_number']
            metadata['year'] = filename_data['year']
        
        return metadata
    
    def _extract_mutagen_metadata(self, file_path: str) -> Dict[str, Any]:
        """Extract metadata using Mutagen library."""
        
        metadata = {}
        
        try:
            audio_file = MutagenFile(file_path)
            
            if audio_file is None:
                logger.warning(f"Mutagen could not read file: {file_path}")
                return metadata
            
            # Extract common metadata fields
            tags = audio_file.tags if hasattr(audio_file, 'tags') and audio_file.tags else {}
            info = audio_file.info if hasattr(audio_file, 'info') else None
            
            # Title
            title = self._get_tag_value(tags, ['TIT2', 'TITLE', '\xa9nam', 'Title'])
            if title:
                metadata['title'] = title
            
            # Artist/Author
            artist = self._get_tag_value(tags, ['TPE1', 'ARTIST', '\xa9ART', 'Artist', 'TPE2', 'ALBUMARTIST', '\xa9alb'])
            if artist:
                metadata['author'] = artist
            
            # Album (often used for book title in audiobooks)
            album = self._get_tag_value(tags, ['TALB', 'ALBUM', '\xa9alb', 'Album'])
            if album and not metadata.get('title'):
                metadata['title'] = album
            
            # Description/Comment
            description = self._get_tag_value(tags, ['COMM::eng', 'COMMENT', '\xa9cmt', 'Comment', 'DESC', 'DESCRIPTION'])
            if description:
                metadata['description'] = description
            
            # Duration
            if info and hasattr(info, 'length'):
                metadata['duration'] = int(info.length)
            
            logger.debug(f"Mutagen extracted: {metadata}")
            
        except ID3NoHeaderError:
            logger.debug(f"No ID3 header found in {file_path}")
        except UnicodeDecodeError as e:
            logger.warning(f"UTF-8 decode error in {file_path}: {e}")
            # Continue without metadata extraction for this file
        except Exception as e:
            logger.warning(f"Couldn't read tags in {os.path.basename(str(file_path))} ({e}); using the file name instead")
        
        return metadata
    
    def _get_tag_value(self, tags: Dict, tag_keys: list) -> Optional[str]:
        """Get tag value from multiple possible tag keys."""
        
        for key in tag_keys:
            if key in tags:
                value = tags[key]
                
                try:
                    # Handle different tag value formats
                    if isinstance(value, list) and len(value) > 0:
                        text = str(value[0]).strip()
                    elif hasattr(value, 'text') and len(value.text) > 0:
                        text = str(value.text[0]).strip()
                    elif isinstance(value, str):
                        text = value.strip()
                    elif hasattr(value, '__str__'):
                        text = str(value).strip()
                    else:
                        continue
                    
                    # Handle encoding issues
                    if isinstance(text, bytes):
                        try:
                            text = text.decode('utf-8')
                        except UnicodeDecodeError:
                            try:
                                text = text.decode('latin-1')
                            except UnicodeDecodeError:
                                text = text.decode('utf-8', errors='ignore')
                    
                    # Clean up the text
                    text = text.strip()
                    if text:
                        return text
                        
                except Exception as e:
                    logger.debug(f"Error processing tag {key}: {e}")
                    continue
        
        return None
    
    def _parse_filename_metadata(self, file_path: str) -> tuple[str, str]:
        """Parse title and author from filename as fallback."""
        
        filename = Path(file_path).stem
        
        # Use enhanced parsing for better accuracy
        parsed_data = self._parse_filename_metadata_enhanced(filename)
        
        return parsed_data['title'], parsed_data['author']
    
    def _parse_filename_metadata_enhanced(self, filename: str) -> Dict[str, Any]:
        """Enhanced filename parsing using outside-in approach.
        
        Handles format: Series # - Book Title - Author (Year Published)
        
        Returns:
            Dict with keys: title, author, series, series_number, year
        """
        import re
        
        result = {
            'title': filename.strip(),
            'author': '',
            'series': None,
            'series_number': None,
            'year': None
        }
        
        if not filename.strip():
            return result
        
        working_filename = filename.strip()
        
        # Step 1: Extract year from end (supports both (YYYY) and [YYYY])
        working_filename, year = self._extract_year_from_filename(working_filename)
        if year:
            result['year'] = year
        
        # Step 2: Extract author from end (component before year)
        working_filename, author = self._extract_author_from_end(working_filename)
        if author:
            result['author'] = author
        
        # Step 3: Extract series from start if it contains number patterns
        working_filename, series, series_number = self._extract_series_from_start(working_filename)
        if series:
            result['series'] = series
            result['series_number'] = series_number
        
        # Step 4: Use remaining as book title, preserving internal dashes
        if working_filename.strip():
            result['title'] = working_filename.strip()
        
        # Improved fallback logic - if we didn't find series but have simple "X - Y" format,
        # it's likely "Author - Title" format, so use legacy parsing
        if (not result['series'] and not result['author'] and 
            ' - ' in filename and len(filename.split(' - ')) == 2):
            legacy_title, legacy_author = self._parse_filename_metadata_legacy(filename)
            result['title'] = legacy_title
            result['author'] = legacy_author
        elif not result['author'] or not result['title'] or result['title'] == filename:
            legacy_title, legacy_author = self._parse_filename_metadata_legacy(filename)
            
            # Only use legacy results if they seem better
            if not result['author'] and legacy_author:
                result['author'] = legacy_author
            if (not result['title'] or result['title'] == filename) and legacy_title != filename:
                result['title'] = legacy_title
        
        return result
    
    def _extract_year_from_filename(self, filename: str) -> tuple[str, int]:
        """Extract year from end of filename.
        
        Supports formats: (YYYY) and [YYYY]
        Uses the last valid year found.
        
        Returns:
            tuple: (filename_without_year, year)
        """
        import re
        
        # Pattern to match year in parentheses or brackets at the end
        year_patterns = [
            r'\s*\((\d{4})\)\s*$',  # (2020)
            r'\s*\[(\d{4})\]\s*$',  # [2020]
        ]
        
        year = None
        working_filename = filename
        
        # Try each pattern and use the last valid year found
        for pattern in year_patterns:
            matches = list(re.finditer(pattern, filename))
            if matches:
                # Use the last match
                last_match = matches[-1]
                year_str = last_match.group(1)
                
                # Validate year (reasonable range)
                year_int = int(year_str)
                if 1800 <= year_int <= 2100:
                    year = year_int
                    # Remove the year from filename
                    working_filename = filename[:last_match.start()].strip()
                    break
        
        return working_filename, year
    
    def _extract_author_from_end(self, filename: str) -> tuple[str, str]:
        """Extract author from end of filename (before year).
        
        Returns:
            tuple: (filename_without_author, author)
        """
        if not filename.strip():
            return filename, ''
        
        # Split by dashes and take the last component as potential author
        parts = [part.strip() for part in filename.split(' - ') if part.strip()]
        
        if len(parts) >= 2:
            # Last part is likely the author
            author = parts[-1]
            remaining_parts = parts[:-1]
            remaining_filename = ' - '.join(remaining_parts)
            
            # Enhanced validation: author should look like a name
            # - Has space (first name + last name) OR
            # - Is reasonable length (3-50 chars) AND doesn't look like a title
            # - Titles often start with "The", "A", "An" or have multiple words that look like title words
            
            title_indicators = ['the ', 'a ', 'an ', 'of ', 'in ', 'on ', 'at ', 'to ', 'for ', 'with ', 'by ']
            looks_like_title = any(author.lower().startswith(indicator) for indicator in title_indicators)
            
            # If it has a space, it's likely "First Last" (author)
            # If it doesn't have a space but doesn't look like a title, it could be a single name author
            if (' ' in author and not looks_like_title) or (3 <= len(author) <= 50 and not looks_like_title):
                return remaining_filename, author
        
        # If no clear author pattern, return original filename and empty author
        return filename, ''
    
    def _extract_series_from_start(self, filename: str) -> tuple[str, str, int]:
        """Extract series from start of filename.
        
        Handles patterns:
        - Series Name #Number
        - Series Name Number
        
        Returns:
            tuple: (filename_without_series, series_name, series_number)
        """
        import re
        
        if not filename.strip():
            return filename, None, None
        
        # Pattern 1: "Series Name #Number - " (with hash)
        hash_pattern = r'^(.+?)\s+#(\d+)\s*-\s*(.+)$'
        match = re.match(hash_pattern, filename)
        if match:
            series_name = match.group(1).strip()
            series_number = int(match.group(2))
            remaining = match.group(3).strip()
            return remaining, series_name, series_number
        
        # Pattern 2: "Series Name Number - " (without hash)
        number_pattern = r'^(.+?)\s+(\d+)\s*-\s*(.+)$'
        match = re.match(number_pattern, filename)
        if match:
            series_name = match.group(1).strip()
            series_number = int(match.group(2))
            remaining = match.group(3).strip()
            
            # Additional validation: series name should be reasonable
            if len(series_name) >= 3 and series_number >= 1:
                return remaining, series_name, series_number
        
        # No series pattern found
        return filename, None, None
    
    def _parse_filename_metadata_legacy(self, filename: str) -> tuple[str, str]:
        """Legacy filename parsing for backward compatibility.
        
        Returns:
            tuple: (title, author)
        """
        # Try "Author - Title" format first
        if ' - ' in filename:
            parts = filename.split(' - ', 1)
            if len(parts) == 2:
                author = parts[0].strip()
                title = parts[1].strip()
                return title, author
        
        # Try "Title by Author" format
        if ' by ' in filename:
            parts = filename.rsplit(' by ', 1)
            if len(parts) == 2:
                title = parts[0].strip()
                author = parts[1].strip()
                return title, author
        
        # Default: use filename as title, no author
        return filename.strip(), ""
    
    def extract_ebook_metadata(self, file_path: str) -> Dict[str, Any]:
        """Extract metadata from ebook file."""
        
        metadata = {
            'title': None,
            'author': None,
            'description': None
        }
        
        if not os.path.exists(file_path):
            logger.error(f"File not found: {file_path}")
            return metadata
        
        try:
            file_ext = Path(file_path).suffix.lower()
            
            if file_ext == '.epub':
                metadata.update(self._extract_epub_metadata(file_path))
            elif file_ext == '.pdf':
                metadata.update(self._extract_pdf_metadata(file_path))
            elif file_ext == '.mobi':
                metadata.update(self._extract_mobi_metadata(file_path))
            
            # Fallback to filename parsing if no metadata found
            if not metadata['title'] or not metadata['author']:
                filename_title, filename_author = self._parse_filename_metadata(file_path)
                if not metadata['title']:
                    metadata['title'] = filename_title
                if not metadata['author']:
                    metadata['author'] = filename_author
            
            logger.debug(f"Extracted ebook metadata for {file_path}: {metadata}")
            
        except Exception as e:
            logger.error(f"Error extracting ebook metadata from {file_path}: {e}")
            # Fallback to filename parsing
            filename_title, filename_author = self._parse_filename_metadata(file_path)
            metadata['title'] = filename_title
            metadata['author'] = filename_author
        
        return metadata
    
    def _extract_epub_metadata(self, file_path: str) -> Dict[str, Any]:
        """Extract metadata from EPUB file."""
        
        metadata = {}
        
        try:
            import zipfile
            import xml.etree.ElementTree as ET
            import os
            
            with zipfile.ZipFile(file_path, 'r') as epub:
                # Find OPF file
                container_path = 'META-INF/container.xml'
                if container_path in epub.namelist():
                    container_content = epub.read(container_path)
                    # Decode content with proper encoding handling
                    try:
                        container_content = container_content.decode('utf-8')
                    except UnicodeDecodeError:
                        try:
                            container_content = container_content.decode('latin-1')
                        except UnicodeDecodeError:
                            container_content = container_content.decode('utf-8', errors='ignore')
                    
                    container_root = ET.fromstring(container_content)
                    
                    # Find OPF file path
                    opf_path = None
                    for rootfile in container_root.findall('.//{urn:oasis:names:tc:opendocument:xmlns:container}rootfile'):
                        opf_path = rootfile.get('full-path')
                        break
                    
                    if opf_path and opf_path in epub.namelist():
                        opf_content = epub.read(opf_path)
                        # Decode content with proper encoding handling
                        try:
                            opf_content = opf_content.decode('utf-8')
                        except UnicodeDecodeError:
                            try:
                                opf_content = opf_content.decode('latin-1')
                            except UnicodeDecodeError:
                                opf_content = opf_content.decode('utf-8', errors='ignore')
                        
                        opf_root = ET.fromstring(opf_content)
                        
                        # Extract metadata
                        ns = {'dc': 'http://purl.org/dc/elements/1.1/', 'opf': 'http://www.idpf.org/2007/opf'}
                        
                        # Title
                        title_elem = opf_root.find('.//dc:title', ns)
                        if title_elem is not None:
                            metadata['title'] = title_elem.text.strip()
                        
                        # Author
                        creator_elem = opf_root.find('.//dc:creator', ns)
                        if creator_elem is not None:
                            metadata['author'] = creator_elem.text.strip()
                        
                        # Description
                        description_elem = opf_root.find('.//dc:description', ns)
                        if description_elem is not None:
                            description_text = description_elem.text.strip() if description_elem.text else ""
                            # Strip HTML tags from description
                            metadata['description'] = self._strip_html_tags(description_text)
            
        except Exception as e:
            logger.error(f"Error extracting EPUB metadata: {e}")
        
        return metadata
    
    def _extract_pdf_metadata(self, file_path: str) -> Dict[str, Any]:
        """Extract metadata from PDF file."""
        
        metadata = {}
        
        try:
            # Try to use PyPDF2 if available
            try:
                import PyPDF2
                
                with open(file_path, 'rb') as pdf_file:
                    pdf_reader = PyPDF2.PdfReader(pdf_file)
                    
                    if pdf_reader.metadata:
                        if '/Title' in pdf_reader.metadata:
                            metadata['title'] = str(pdf_reader.metadata['/Title']).strip()
                        if '/Author' in pdf_reader.metadata:
                            metadata['author'] = str(pdf_reader.metadata['/Author']).strip()
                        if '/Subject' in pdf_reader.metadata:
                            metadata['description'] = str(pdf_reader.metadata['/Subject']).strip()
                
            except ImportError:
                logger.debug("PyPDF2 not available for PDF metadata extraction")
        
        except Exception as e:
            logger.error(f"Error extracting PDF metadata: {e}")
        
        return metadata
    
    def _extract_mobi_metadata(self, file_path: str) -> Dict[str, Any]:
        """Extract metadata from MOBI file."""
        
        metadata = {}
        
        # MOBI metadata extraction is complex and would require specialized libraries
        # For now, we'll rely on filename parsing
        logger.debug(f"MOBI metadata extraction not implemented, using filename for {file_path}")
        
        return metadata
    
    def get_cover_art_url(self, cover_art_path: str) -> Optional[str]:
        """Get URL for cover art file."""
        
        if not cover_art_path or not os.path.exists(cover_art_path):
            return None
        
        # Convert absolute path to relative URL
        try:
            relative_path = os.path.relpath(cover_art_path, self.config.static_path)
            return f"/static/{relative_path.replace(os.sep, '/')}"
        except Exception as e:
            logger.error(f"Error generating cover art URL: {e}")
            return None
    
    def _strip_html_tags(self, text: str) -> str:
        """Strip HTML tags from text for better readability."""
        if not text:
            return ""
        
        import re
        
        # Remove HTML tags
        text = re.sub(r'<[^>]+>', '', text)
        
        # Replace common HTML entities
        html_entities = {
            '&amp;': '&',
            '&lt;': '<',
            '&gt;': '>',
            '&quot;': '"',
            '&#39;': "'",
            '&nbsp;': ' ',
            '&mdash;': '—',
            '&ndash;': '–',
            '&hellip;': '...',
            '&rsquo;': "'",
            '&lsquo;': "'",
            '&rdquo;': '"',
            '&ldquo;': '"'
        }
        
        for entity, replacement in html_entities.items():
            text = text.replace(entity, replacement)
        
        # Clean up extra whitespace
        text = re.sub(r'\s+', ' ', text).strip()
        
        return text


# Global extractor instance
_extractor: Optional[MetadataExtractor] = None

def get_metadata_extractor() -> MetadataExtractor:
    """Get the global metadata extractor instance."""
    global _extractor
    if _extractor is None:
        _extractor = MetadataExtractor()
    return _extractor