"""File system watcher for monitoring audiobook and ebook directories."""

import os
import logging
import time
import threading
from pathlib import Path
from typing import Set, Dict, Callable, Optional
from datetime import datetime, timedelta

from watchdog.observers import Observer
from watchdog.events import FileSystemEventHandler, FileSystemEvent

from config import get_config
from media_scanner import get_media_scanner

logger = logging.getLogger(__name__)

class MediaFileHandler(FileSystemEventHandler):
    """Handler for media file system events."""
    
    def __init__(self, callback: Callable[[str, str], None], supported_extensions: Set[str]):
        super().__init__()
        self.callback = callback
        self.supported_extensions = supported_extensions
        self.debounce_delay = 2.0  # seconds
        self.pending_events: Dict[str, datetime] = {}
        self.lock = threading.Lock()
        
        # Start debounce timer
        self.debounce_timer = threading.Timer(self.debounce_delay, self._process_pending_events)
        self.debounce_timer.daemon = True
        self.debounce_timer.start()
    
    def on_any_event(self, event: FileSystemEvent):
        """Handle any file system event."""
        
        if event.is_directory:
            return
        
        file_path = event.src_path
        
        # Check if file has supported extension
        if not self._is_supported_file(file_path):
            return
        
        # Determine event type
        event_type = self._get_event_type(event)
        
        if event_type:
            logger.debug(f"File event: {event_type} - {file_path}")
            self._debounce_event(file_path, event_type)
    
    def _is_supported_file(self, file_path: str) -> bool:
        """Check if file has supported extension."""
        return Path(file_path).suffix.lower() in self.supported_extensions
    
    def _get_event_type(self, event: FileSystemEvent) -> Optional[str]:
        """Get normalized event type."""
        
        event_type = event.event_type
        
        if event_type in ['created', 'modified']:
            # Check if file actually exists (sometimes we get events for temp files)
            if os.path.exists(event.src_path):
                return 'changed'
        elif event_type == 'deleted':
            return 'deleted'
        elif event_type == 'moved':
            # Handle moved events as delete + create
            if hasattr(event, 'dest_path'):
                # File was moved - treat as delete old + create new
                return 'moved'
        
        return None
    
    def _debounce_event(self, file_path: str, event_type: str):
        """Debounce file system events to prevent excessive processing."""
        
        with self.lock:
            # Update pending events
            self.pending_events[file_path] = datetime.now()
            
            # Store event type for processing
            setattr(self, f"_event_type_{file_path}", event_type)
    
    def _process_pending_events(self):
        """Process pending events after debounce delay."""
        
        while True:
            try:
                time.sleep(self.debounce_delay)
                
                with self.lock:
                    now = datetime.now()
                    cutoff_time = now - timedelta(seconds=self.debounce_delay)
                    
                    # Find events that are ready to process
                    ready_events = []
                    for file_path, event_time in list(self.pending_events.items()):
                        if event_time <= cutoff_time:
                            event_type = getattr(self, f"_event_type_{file_path}", 'changed')
                            ready_events.append((file_path, event_type))
                            
                            # Clean up
                            del self.pending_events[file_path]
                            if hasattr(self, f"_event_type_{file_path}"):
                                delattr(self, f"_event_type_{file_path}")
                    
                    # Process ready events
                    for file_path, event_type in ready_events:
                        try:
                            self.callback(file_path, event_type)
                        except Exception as e:
                            logger.error(f"Error processing file event {file_path}: {e}")
            
            except Exception as e:
                logger.error(f"Error in debounce processing: {e}")


class FileWatcher:
    """File system watcher for media directories."""
    
    def __init__(self):
        self.config = get_config()
        self.observer = Observer()
        self.is_running = False
        self.handlers = []
        
        # Get media scanner for supported extensions
        self.media_scanner = get_media_scanner()
        
        # Callbacks for different event types
        self.change_callbacks = []
        self.delete_callbacks = []
    
    def add_change_callback(self, callback: Callable[[str], None]):
        """Add callback for file change events."""
        self.change_callbacks.append(callback)
    
    def add_delete_callback(self, callback: Callable[[str], None]):
        """Add callback for file delete events."""
        self.delete_callbacks.append(callback)
    
    def start_watching(self):
        """Start watching media directories."""
        
        if self.is_running:
            logger.warning("File watcher is already running")
            return
        
        logger.info("Starting file system watcher")
        
        try:
            # Watch audiobook directory
            if os.path.exists(self.config.audiobook_path):
                audiobook_handler = MediaFileHandler(
                    self._handle_audiobook_event,
                    self.media_scanner.get_supported_audiobook_extensions()
                )
                self.observer.schedule(
                    audiobook_handler,
                    self.config.audiobook_path,
                    recursive=True
                )
                self.handlers.append(audiobook_handler)
                logger.info(f"Watching audiobook directory: {self.config.audiobook_path}")
            else:
                logger.warning(f"Audiobook directory does not exist: {self.config.audiobook_path}")
            
            # Watch ebook directory
            if os.path.exists(self.config.ebook_path):
                ebook_handler = MediaFileHandler(
                    self._handle_ebook_event,
                    self.media_scanner.get_supported_ebook_extensions()
                )
                self.observer.schedule(
                    ebook_handler,
                    self.config.ebook_path,
                    recursive=True
                )
                self.handlers.append(ebook_handler)
                logger.info(f"Watching ebook directory: {self.config.ebook_path}")
            else:
                logger.warning(f"Ebook directory does not exist: {self.config.ebook_path}")
            
            # Start observer
            self.observer.start()
            self.is_running = True
            logger.info("File watcher started successfully")
            
        except Exception as e:
            logger.error(f"Error starting file watcher: {e}")
            raise
    
    def stop_watching(self):
        """Stop watching media directories."""
        
        if not self.is_running:
            return
        
        logger.info("Stopping file system watcher")
        
        try:
            self.observer.stop()
            self.observer.join(timeout=5.0)
            self.is_running = False
            self.handlers.clear()
            logger.info("File watcher stopped")
            
        except Exception as e:
            logger.error(f"Error stopping file watcher: {e}")
    
    def _handle_audiobook_event(self, file_path: str, event_type: str):
        """Handle audiobook file events."""
        
        logger.info(f"Audiobook file {event_type}: {file_path}")
        
        if event_type == 'deleted':
            # Notify delete callbacks
            for callback in self.delete_callbacks:
                try:
                    callback(file_path)
                except Exception as e:
                    logger.error(f"Error in delete callback: {e}")
        else:
            # Notify change callbacks
            for callback in self.change_callbacks:
                try:
                    callback(file_path)
                except Exception as e:
                    logger.error(f"Error in change callback: {e}")
    
    def _handle_ebook_event(self, file_path: str, event_type: str):
        """Handle ebook file events."""
        
        logger.info(f"Ebook file {event_type}: {file_path}")
        
        if event_type == 'deleted':
            # Notify delete callbacks
            for callback in self.delete_callbacks:
                try:
                    callback(file_path)
                except Exception as e:
                    logger.error(f"Error in delete callback: {e}")
        else:
            # Notify change callbacks
            for callback in self.change_callbacks:
                try:
                    callback(file_path)
                except Exception as e:
                    logger.error(f"Error in change callback: {e}")
    
    def trigger_full_scan(self):
        """Trigger a full media scan."""
        
        logger.info("Triggering full media scan")
        
        try:
            self.media_scanner.update_database()
            logger.info("Full media scan completed")
        except Exception as e:
            logger.error(f"Error during full media scan: {e}")
    
    def is_watching(self) -> bool:
        """Check if watcher is currently running."""
        return self.is_running


# Global file watcher instance
_file_watcher: Optional[FileWatcher] = None

def get_file_watcher() -> FileWatcher:
    """Get the global file watcher instance."""
    global _file_watcher
    if _file_watcher is None:
        _file_watcher = FileWatcher()
    return _file_watcher

def setup_file_watcher():
    """Set up file watcher with default callbacks."""
    
    watcher = get_file_watcher()
    
    # Add callback to trigger database update on file changes
    def on_file_change(file_path: str):
        """Handle file change events."""
        logger.debug(f"File changed, triggering scan: {file_path}")
        # Trigger a full scan to update database
        # In a production system, you might want to be more selective
        watcher.trigger_full_scan()
        
        # If it's a new audiobook file, enhance its description
        if watcher.media_scanner.is_supported_audiobook_file(file_path):
            try:
                import asyncio
                # Schedule description enhancement for the new file
                asyncio.create_task(watcher.media_scanner.enhance_descriptions_for_new_files([file_path]))
            except Exception as e:
                logger.debug(f"Could not schedule description enhancement for {file_path}: {e}")
    
    def on_file_delete(file_path: str):
        """Handle file delete events."""
        logger.debug(f"File deleted, triggering cleanup: {file_path}")
        # Trigger a full scan to clean up database
        watcher.trigger_full_scan()
    
    watcher.add_change_callback(on_file_change)
    watcher.add_delete_callback(on_file_delete)
    
    return watcher