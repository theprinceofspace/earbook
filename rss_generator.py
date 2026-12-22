"""RSS feed generator for audiobook library."""

import os
import logging
import re
from datetime import datetime, timezone
from typing import List, Optional
from xml.etree.ElementTree import Element, SubElement, tostring
from xml.dom import minidom
from urllib.parse import quote
import html

from config import get_config
from media_type import mime_type, proper_filename
from covers import feed_cover_version
from accounts import get_setting
from database import get_db, close_db, AudiobookRepository

logger = logging.getLogger(__name__)

class RSSGenerator:
    """Generate RSS 2.0 feeds with iTunes podcast extensions."""
    
    def __init__(self):
        self.config = get_config()
    
    def generate_feed(self, base_url: str, feed_key: str = "") -> str:
        """Generate complete RSS feed XML. base_url is the public address, e.g. https://books.example.com"""
        self.base_url = base_url.rstrip("/")
        self.feed_key = feed_key
        
        logger.info("Generating RSS feed")
        
        try:
            # Get all audiobooks from database
            db = get_db()
            try:
                audiobook_repo = AudiobookRepository(db)
                audiobooks = audiobook_repo.get_all()
                logger.info(f"Found {len(audiobooks)} audiobooks for RSS feed")
            finally:
                close_db(db)
            
            # Create RSS XML structure (sync version)
            rss_xml = self._create_rss_structure(audiobooks)
            
            # Format XML with proper indentation
            formatted_xml = self._format_xml(rss_xml)
            
            logger.info("RSS feed generated successfully")
            return formatted_xml
            
        except Exception as e:
            logger.error(f"Error generating RSS feed: {e}")
            raise
    
    def _create_rss_structure(self, audiobooks: List) -> Element:
        """Create the RSS XML structure (sync version)."""
        
        # Root RSS element
        rss = Element('rss')
        rss.set('version', '2.0')
        rss.set('xmlns:itunes', 'http://www.itunes.com/dtds/podcast-1.0.dtd')
        rss.set('xmlns:content', 'http://purl.org/rss/1.0/modules/content/')
        rss.set('xmlns:podcast', 'https://podcastindex.org/namespace/1.0')
        rss.set('xmlns:googleplay', 'http://www.google.com/schemas/play-podcasts/1.0')
        
        # Channel element
        channel = SubElement(rss, 'channel')
        
        # Channel metadata
        self._add_channel_metadata(channel)
        
        # Add audiobook items (sync version)
        for audiobook in audiobooks:
            try:
                self._add_audiobook_item_sync(channel, audiobook)
            except Exception as e:
                logger.error(f"Error adding audiobook {audiobook.title} to feed: {e}")
                continue
        
        return rss
    
    def _add_channel_metadata(self, channel: Element):
        """Add channel-level metadata."""
        
        # Required RSS elements
        title = SubElement(channel, 'title')
        title.text = get_setting('feed_title')
        
        description = SubElement(channel, 'description')
        description.text = get_setting('feed_description')
        
        link = SubElement(channel, 'link')
        link.text = f"{self.base_url}/"
        
        language = SubElement(channel, 'language')
        language.text = 'en-us'
        
        # iTunes-specific elements
        itunes_title = SubElement(channel, 'itunes:title')
        itunes_title.text = get_setting('feed_title')
        
        itunes_description = SubElement(channel, 'itunes:description')
        itunes_description.text = get_setting('feed_description')
        
        itunes_author = SubElement(channel, 'itunes:author')
        itunes_author.text = 'Earbook'
        
        # Prevent discovery in podcast directories
        itunes_block = SubElement(channel, 'itunes:block')
        itunes_block.text = 'yes'
        # Ask every directory to leave this private feed out of search and listings
        SubElement(channel, 'googleplay:block').text = 'yes'
        SubElement(channel, 'podcast:block').text = 'yes'
        SubElement(channel, 'podcast:locked').text = 'yes'
        
        itunes_explicit = SubElement(channel, 'itunes:explicit')
        itunes_explicit.text = 'false'
        
        # Add logo if configured - use square logo for RSS feed
        square_logo_url = f"{self.base_url}/static/feed-artwork.png"
        
        # RSS image
        image = SubElement(channel, 'image')
        image_url = SubElement(image, 'url')
        image_url.text = square_logo_url
        image_title = SubElement(image, 'title')
        image_title.text = get_setting('feed_title')
        image_link = SubElement(image, 'link')
        image_link.text = f"{self.base_url}/"
        
        # iTunes image
        itunes_image = SubElement(channel, 'itunes:image')
        itunes_image.set('href', square_logo_url)
        
        # Generator
        generator = SubElement(channel, 'generator')
        generator.text = 'Earbook'
        
        # Last build date
        last_build_date = SubElement(channel, 'lastBuildDate')
        last_build_date.text = self._format_rfc2822_date(datetime.now(timezone.utc))
    
    def _add_audiobook_item_sync(self, channel: Element, audiobook):
        """Add an audiobook as an RSS item (sync version without Google Books API)."""
        
        item = SubElement(channel, 'item')
        
        # Sanitize title and author
        clean_title = self._sanitize_for_xml(audiobook.title) if audiobook.title else None
        clean_author = self._sanitize_for_xml(audiobook.author) if audiobook.author else None
        
        # Title - use filename as episode title
        title = SubElement(item, 'title')
        filename_without_ext = os.path.splitext(os.path.basename(audiobook.file_path))[0]
        title.text = self._sanitize_for_xml(filename_without_ext)
        
        # Description - use file metadata or leave blank
        description = SubElement(item, 'description')
        description_text = ""
        
        if audiobook.description:
            # Strip HTML tags from description for RSS compatibility
            clean_description = self._strip_html_tags(audiobook.description)
            description_text = self._sanitize_for_xml(clean_description)
            logger.debug(f"Using file metadata description for {audiobook.title}: {len(clean_description)} chars")
        else:
            # Leave description blank if no description is available
            description_text = ""
            logger.debug(f"No description found for {audiobook.title}, leaving blank")
        
        description.text = description_text
        
        # GUID (unique identifier)
        guid = SubElement(item, 'guid')
        guid.text = f"audiobook_{audiobook.id}"
        guid.set('isPermaLink', 'false')
        
        # Publication date - use file creation date if available, fall back to database date
        pub_date = SubElement(item, 'pubDate')
        if audiobook.file_created_at:
            pub_date.text = self._format_rfc2822_date(audiobook.file_created_at)
        elif audiobook.created_at:
            pub_date.text = self._format_rfc2822_date(audiobook.created_at)
        else:
            pub_date.text = self._format_rfc2822_date(datetime.now(timezone.utc))
        
        # Enclosure (audio file)
        enclosure = SubElement(item, 'enclosure')
        file_url = self._get_file_url(audiobook)
        enclosure.set('url', file_url)
        enclosure.set('length', str(audiobook.file_size or 0))
        enclosure.set('type', self._get_mime_type(audiobook.file_path))
        
        # iTunes-specific elements
        itunes_title = SubElement(item, 'itunes:title')
        itunes_title.text = title.text
        
        itunes_author = SubElement(item, 'itunes:author')
        itunes_author.text = clean_author or 'Unknown Author'
        
        itunes_summary = SubElement(item, 'itunes:summary')
        itunes_summary.text = description_text
        
        # Duration
        if audiobook.duration:
            itunes_duration = SubElement(item, 'itunes:duration')
            itunes_duration.text = self._format_duration(audiobook.duration)
        
        # Cover art: the real cover, or the generated title cover. The version changes when
        # a real cover turns up, so podcast apps fetch it instead of keeping the old one.
        itunes_image = SubElement(item, 'itunes:image')
        key = f"&key={self.feed_key}" if self.feed_key else ""
        ver = feed_cover_version("audiobook", audiobook.id)
        itunes_image.set('href', f"{self.base_url}/cover/audiobook/{audiobook.id}.jpg?v={ver}{key}")

        # Explicit content
        itunes_explicit = SubElement(item, 'itunes:explicit')
        itunes_explicit.text = 'false'
    
    def _sanitize_for_xml(self, text: str) -> str:
        """Sanitize text for XML/RSS compatibility.
        
        Handles problematic characters that can break RSS feeds.
        """
        if not text:
            return "Unknown"
        
        # Replace problematic characters BEFORE HTML escaping
        replacements = {
            '&': ' and ',        # Ampersands to 'and' (do this first)
            ',': ' -',           # Commas to dashes
            ';': ' -',           # Semicolons to dashes
            ':': ' -',           # Colons to dashes
            '"': "'",            # Double quotes to single quotes
            '"': "'",            # Smart double quotes to single quotes
            '"': "'",            # Smart double quotes to single quotes
            ''': "'",            # Smart single quotes to regular single quotes
            ''': "'",            # Smart single quotes to regular single quotes
            '|': '-',            # Pipes to dashes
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
        
        # Apply character replacements first
        sanitized = text
        for old_char, new_char in replacements.items():
            sanitized = sanitized.replace(old_char, new_char)
        
        # Remove any remaining control characters
        sanitized = re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]', '', sanitized)
        
        # Clean up multiple spaces and dashes
        sanitized = re.sub(r'\s+', ' ', sanitized)  # Multiple spaces to single space
        sanitized = re.sub(r'-+', '-', sanitized)   # Multiple dashes to single dash
        
        # Clean up leading/trailing spaces and dashes
        sanitized = sanitized.strip(' -')
        
        # Ensure we don't return empty strings
        if not sanitized:
            return "Unknown"
        
        # Finally, escape any remaining XML characters (< > &)
        # This should be minimal since we've already handled most problematic chars
        sanitized = html.escape(sanitized, quote=False)  # Don't escape quotes since we normalized them
        
        return sanitized
    
    def _strip_html_tags(self, text: str) -> str:
        """Strip HTML tags from text for RSS compatibility."""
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
    
    def _get_file_url(self, audiobook) -> str:
        """URL for an episode's audio. The name ends in an extension that matches
        the file's real contents, and the path doesn't reveal folder names."""
        name = quote(proper_filename(audiobook.file_path))
        key = f"?key={self.feed_key}" if self.feed_key else ""
        return f"{self.base_url}/audio/{audiobook.id}/{name}{key}"

    def _get_mime_type(self, file_path: str) -> str:
        return mime_type(file_path)

    def _format_duration(self, seconds: int) -> str:
        """Format duration in HH:MM:SS format."""
        
        hours = seconds // 3600
        minutes = (seconds % 3600) // 60
        seconds = seconds % 60
        
        return f"{hours:02d}:{minutes:02d}:{seconds:02d}"
    
    def _format_rfc2822_date(self, dt: datetime) -> str:
        """Format datetime in RFC 2822 format for RSS."""
        
        # Ensure timezone info
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        
        return dt.strftime('%a, %d %b %Y %H:%M:%S %z')
    
    def _format_xml(self, element: Element) -> str:
        """Format XML with proper indentation."""
        
        # Convert to string
        rough_string = tostring(element, encoding='unicode')
        
        # Parse and format with minidom
        reparsed = minidom.parseString(rough_string)
        formatted = reparsed.toprettyxml(indent="  ", encoding=None)
        
        # Remove empty lines and fix XML declaration
        lines = [line for line in formatted.split('\n') if line.strip()]
        
        # Ensure proper XML declaration
        if not lines[0].startswith('<?xml'):
            lines.insert(0, '<?xml version="1.0" encoding="UTF-8"?>')
        
        return '\n'.join(lines)
    
    def get_feed_stats(self) -> dict:
        """Get statistics about the RSS feed."""
        
        try:
            db = get_db()
            try:
                audiobook_repo = AudiobookRepository(db)
                audiobooks = audiobook_repo.get_all()
                
                total_books = len(audiobooks)
                total_duration = sum(book.duration or 0 for book in audiobooks)
                total_size = sum(book.file_size or 0 for book in audiobooks)
                
                # Count by format
                formats = {}
                for book in audiobooks:
                    ext = os.path.splitext(book.file_path)[1].lower()
                    formats[ext] = formats.get(ext, 0) + 1
                
                return {
                    'total_books': total_books,
                    'total_duration_seconds': total_duration,
                    'total_duration_formatted': self._format_duration(total_duration),
                    'total_size_bytes': total_size,
                    'total_size_mb': round(total_size / (1024 * 1024), 2),
                    'formats': formats,
                    'last_updated': datetime.now(timezone.utc).isoformat()
                }
                
            finally:
                close_db(db)
                
        except Exception as e:
            logger.error(f"Error getting feed stats: {e}")
            return {
                'error': str(e),
                'last_updated': datetime.now(timezone.utc).isoformat()
            }


# Global RSS generator instance
_rss_generator: Optional[RSSGenerator] = None

def get_rss_generator() -> RSSGenerator:
    """Get the global RSS generator instance."""
    global _rss_generator
    if _rss_generator is None:
        _rss_generator = RSSGenerator()
    return _rss_generator