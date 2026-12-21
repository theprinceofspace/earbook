"""Main FastAPI application for the audiobook RSS system."""

import logging
import re
from datetime import datetime, timezone
from pathlib import Path
from fastapi import FastAPI, HTTPException, Depends, Request, status
from fastapi.staticfiles import StaticFiles
from fastapi.responses import HTMLResponse, Response, FileResponse, RedirectResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.templating import Jinja2Templates
from contextlib import asynccontextmanager
import os
from urllib.parse import unquote
from typing import List, Optional, Dict
from pydantic import BaseModel
import httpx
import asyncio

from config import get_config
from database import init_database, get_database
from auth import setup_auth_middleware, get_current_user, session_auth, authenticate_password
from rss_generator import get_rss_generator
from media_scanner import get_media_scanner
from file_watcher import setup_file_watcher
from media_type import mime_type, proper_filename

logger = logging.getLogger(__name__)
security = HTTPBasic()

class LoginRequest(BaseModel):
    password: str

# Initialize templates
templates = Jinja2Templates(directory="templates")

@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application lifespan manager."""
    # Startup
    config = get_config()
    logger.info("Starting earbook system")
    logger.info(f"Audiobook path: {config.audiobook_path}")
    logger.info(f"Ebook path: {config.ebook_path}")
    
    # Initialize database
    await init_database()
    logger.info("Database initialized")
    
    # Perform initial media scan
    try:
        media_scanner = get_media_scanner()
        media_scanner.update_database()
        logger.info("Initial media scan completed")
    except Exception as e:
        logger.error(f"Error during initial media scan: {e}")
    
    # Set up and start file watcher
    try:
        file_watcher = setup_file_watcher()
        file_watcher.start_watching()
        logger.info("File watcher started")
    except Exception as e:
        logger.error(f"Error starting file watcher: {e}")
    
    yield
    
    # Shutdown
    logger.info("Shutting down earbook system")
    
    # Stop file watcher
    try:
        from file_watcher import get_file_watcher
        watcher = get_file_watcher()
        watcher.stop_watching()
        logger.info("File watcher stopped")
    except Exception as e:
        logger.error(f"Error stopping file watcher: {e}")

# Create FastAPI app
app = FastAPI(
    title="Earbook",
    description="Your audiobook and ebook library, with a private podcast feed",
    version="1.0.0",
    lifespan=lifespan
)

# Set up authentication middleware
setup_auth_middleware(app)

# Mount static files
config = get_config()
app.mount("/static", StaticFiles(directory=config.static_path), name="static")

@app.get("/health")
async def health_check():
    """Health check for Docker. Says nothing about the library."""
    try:
        get_database().get_audiobook_by_id(0)
        return {"status": "healthy"}
    except Exception as e:
        logger.error(f"Health check failed: {e}")
        return Response(content='{"status": "unhealthy"}', media_type="application/json", status_code=503)

@app.get("/login", response_class=HTMLResponse)
async def login_page(request: Request):
    """Login page."""
    return templates.TemplateResponse("login.html", {"request": request})

@app.post("/api/login")
async def login(login_request: LoginRequest, request: Request):
    """Handle login form submission."""
    import secrets
    
    if authenticate_password(login_request.password):
        # Create session token
        session_token = secrets.token_urlsafe(32)
        session_auth.create_session(session_token)
        
        # Create response with session cookie
        response = Response(
            content='{"status": "success"}',
            media_type="application/json",
            status_code=200
        )
        response.set_cookie(
            key="earbook_session",
            value=session_token,
            httponly=True,
            secure=request.url.scheme == "https",  # works on plain http at home, locked to https when used
            samesite="lax",
            max_age=30 * 24 * 60 * 60  # 30 days
        )
        return response
    else:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid password"
        )

@app.get("/podcast.xml", response_class=Response)
async def get_rss_feed(request: Request, credentials: HTTPBasicCredentials = Depends(security)):
    """Podcast feed. Authentication is checked by the middleware."""
    get_current_user(credentials)

    try:
        rss_generator = get_rss_generator()
        rss_xml = rss_generator.generate_feed(public_base_url(request))
        
        return Response(
            content=rss_xml,
            media_type="application/rss+xml",
            headers={
                "Content-Type": "application/rss+xml; charset=utf-8",
                "Cache-Control": "no-cache, no-store, must-revalidate",
                "Pragma": "no-cache",
                "Expires": "0"
            }
        )
        
    except Exception as e:
        logger.error(f"Error generating RSS feed: {e}")
        raise HTTPException(status_code=500, detail="Error generating RSS feed")

@app.get("/api/library/stats")
async def get_library_stats():
    """Get library statistics including audiobooks and ebooks."""
    
    try:
        db = get_database()
        
        # Get audiobook stats
        audiobooks = db.get_all_audiobooks()
        audiobook_count = len(audiobooks)
        audiobook_size = sum(book.file_size or 0 for book in audiobooks)
        
        # Get ebook stats
        ebooks = db.get_all_ebooks()
        ebook_count = len(ebooks)
        ebook_size = sum(book.file_size or 0 for book in ebooks)
        
        return {
            "audiobooks": {
                "count": audiobook_count,
                "size_bytes": audiobook_size
            },
            "ebooks": {
                "count": ebook_count,
                "size_bytes": ebook_size
            },
            "total": {
                "count": audiobook_count + ebook_count,
                "size_bytes": audiobook_size + ebook_size
            },
            "last_updated": datetime.now(timezone.utc).isoformat()
        }
        
    except Exception as e:
        logger.error(f"Error getting library stats: {e}")
        raise HTTPException(status_code=500, detail="Error getting library statistics")

@app.get("/api/rss/stats")
async def get_rss_stats():
    """Get RSS feed statistics."""
    
    try:
        rss_generator = get_rss_generator()
        stats = rss_generator.get_feed_stats()
        return stats
        
    except Exception as e:
        logger.error(f"Error getting RSS stats: {e}")
        raise HTTPException(status_code=500, detail="Error getting RSS statistics")
def _inside(folder: str, path: str) -> bool:
    folder = os.path.realpath(folder)
    path = os.path.realpath(path)
    return os.path.commonpath([folder, path]) == folder


def public_base_url(request: Request) -> str:
    """Address used in feed links: the configured public address, or the one this request came in on."""
    return config.public_url or str(request.base_url).rstrip("/")


def _audio_response(full_path: str) -> FileResponse:
    return FileResponse(
        path=full_path,
        media_type=mime_type(full_path),
        filename=proper_filename(full_path),
        content_disposition_type="inline",
        headers={"Accept-Ranges": "bytes", "Cache-Control": "private, max-age=3600"},
    )


@app.get("/audio/{audiobook_id}/{name}")
async def serve_audio(audiobook_id: int, name: str):
    """Audio for podcast apps. The name in the URL is cosmetic; the id picks the file."""
    book = get_database().get_audiobook_by_id(audiobook_id)
    if not book or not _inside(config.audiobook_path, book.file_path) or not os.path.isfile(book.file_path):
        raise HTTPException(status_code=404, detail="File not found")
    return _audio_response(book.file_path)


@app.get("/audiobooks/{file_path:path}")
async def serve_audiobook_file(file_path: str):
    """Older path-based audio links, kept so existing subscriptions keep working."""
    full_path = os.path.join(config.audiobook_path, unquote(file_path))
    if not _inside(config.audiobook_path, full_path):
        raise HTTPException(status_code=403, detail="Access denied")
    if not os.path.isfile(full_path):
        raise HTTPException(status_code=404, detail="File not found")
    return _audio_response(full_path)

# Ebook endpoints
@app.get("/api/library")
async def get_library(format_filter: str = "all"):
    """Get all books (audiobooks and ebooks) for the unified library."""
    
    try:
        db = get_database()
        library_items = []
        
        # Get audiobooks if requested
        if format_filter in ["all", "audiobooks"]:
            audiobooks = db.get_all_audiobooks()
            for audiobook in audiobooks:
                # Extract file format from file extension
                file_format = Path(audiobook.file_path).suffix.lower().lstrip('.')
                if not file_format:
                    file_format = 'm4b'  # default fallback
                
                library_items.append({
                    "id": audiobook.id,
                    "title": audiobook.title,
                    "author": audiobook.author,
                    "format": file_format,
                    "file_path": audiobook.file_path,
                    "file_size": audiobook.file_size,
                    "duration": audiobook.duration,
                    "description": audiobook.description,
                    "year": audiobook.year,
                    "series": audiobook.series,
                    "series_number": audiobook.series_number,
                    "created_at": audiobook.created_at.isoformat(),
                    "type": "audiobook"
                })
        
        # Get ebooks if requested
        if format_filter in ["all", "ebooks"]:
            ebooks = db.get_all_ebooks()
            for ebook in ebooks:
                library_items.append({
                    "id": ebook.id,
                    "title": ebook.title,
                    "author": ebook.author,
                    "format": ebook.format,
                    "file_path": ebook.file_path,
                    "file_size": ebook.file_size,
                    "cover_path": ebook.cover_path,
                    "description": ebook.description,
                    "year": ebook.year,
                    "created_at": ebook.created_at.isoformat(),
                    "type": "ebook"
                })
        
        return library_items
        
    except Exception as e:
        logger.error(f"Error getting library: {e}")
        raise HTTPException(status_code=500, detail="Error getting library")

@app.get("/api/ebooks")
async def get_ebooks():
    """Get all ebooks."""
    
    try:
        db = get_database()
        ebooks = db.get_all_ebooks()
        
        return [
            {
                "id": ebook.id,
                "title": ebook.title,
                "author": ebook.author,
                "format": ebook.format,
                "file_path": ebook.file_path,
                "file_size": ebook.file_size,
                "cover_path": ebook.cover_path,
                "description": ebook.description,
                "year": ebook.year,
                "created_at": ebook.created_at.isoformat()
            }
            for ebook in ebooks
        ]
        
    except Exception as e:
        logger.error(f"Error getting ebooks: {e}")
        raise HTTPException(status_code=500, detail="Error getting ebooks")

@app.get("/api/ebooks/{ebook_id}/download")
async def download_ebook(ebook_id: int):
    """Download an ebook file."""
    
    try:
        db = get_database()
        ebook = db.get_ebook_by_id(ebook_id)
        
        if not ebook:
            raise HTTPException(status_code=404, detail="Ebook not found")
        
        # Security check - ensure path is within ebook directory
        config = get_config()
        if not _inside(config.ebook_path, ebook.file_path):
            raise HTTPException(status_code=403, detail="Access denied")
        
        # Check if file exists
        if not os.path.exists(ebook.file_path) or not os.path.isfile(ebook.file_path):
            raise HTTPException(status_code=404, detail="File not found")
        
        # Serve file
        return FileResponse(
            path=ebook.file_path,
            media_type="application/octet-stream",
            filename=os.path.basename(ebook.file_path)
        )
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error downloading ebook {ebook_id}: {e}")
        raise HTTPException(status_code=500, detail="Error downloading ebook")

@app.get("/api/audiobooks/{audiobook_id}/download")
async def download_audiobook(audiobook_id: int):
    """Download an audiobook file."""
    
    try:
        db = get_database()
        audiobook = db.get_audiobook_by_id(audiobook_id)
        
        if not audiobook:
            raise HTTPException(status_code=404, detail="Audiobook not found")
        
        # Security check - ensure path is within audiobook directory
        config = get_config()
        if not _inside(config.audiobook_path, audiobook.file_path):
            raise HTTPException(status_code=403, detail="Access denied")
        
        # Check if file exists
        if not os.path.exists(audiobook.file_path) or not os.path.isfile(audiobook.file_path):
            raise HTTPException(status_code=404, detail="File not found")
        
        # Serve file
        return FileResponse(
            path=audiobook.file_path,
            media_type=mime_type(audiobook.file_path),
            filename=proper_filename(audiobook.file_path)
        )
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error downloading audiobook {audiobook_id}: {e}")
        raise HTTPException(status_code=500, detail="Error downloading audiobook")

@app.get("/api/ebooks/{ebook_id}/cover")
async def get_ebook_cover(ebook_id: int):
    """Get ebook cover image via Google Books API."""
    
    try:
        db = get_database()
        ebook = db.get_ebook_by_id(ebook_id)
        
        if not ebook:
            logger.warning(f"Ebook not found for cover request: {ebook_id}")
            raise HTTPException(status_code=404, detail="Ebook not found")
        
        logger.info(f"Fetching cover for ebook {ebook_id}: '{ebook.title}' by '{ebook.author or 'Unknown'}'")
        
        # 1️⃣ Normalize title and author for Google Books search
        clean_title = _normalize_book_title(ebook.title)
        clean_author = _normalize_author_name(ebook.author or '')
        
        logger.info(f"Normalized: '{clean_title}' by '{clean_author}' (from '{ebook.title}' by '{ebook.author or ''}')")
        
        # Try to get cover from Google Books API with fallback strategy
        async with httpx.AsyncClient(timeout=30.0) as client:
            
            # 3️⃣ Implement fallback search ladder
            search_queries = []
            
            # Strategy 1: Quoted title and author (most specific)
            if clean_title and clean_author:
                search_queries.append(f'"{clean_title}" "{clean_author}"')
            
            # Strategy 2: Quoted title only
            if clean_title:
                search_queries.append(f'"{clean_title}"')
            
            # Strategy 3: Unquoted title and author (broadest)
            if clean_title and clean_author:
                search_queries.append(f'{clean_title} {clean_author}')
            elif clean_title:
                search_queries.append(clean_title)
            
            # Try each search strategy until we find a cover
            for i, query in enumerate(search_queries):
                logger.info(f"Google Books search strategy {i+1}: '{query}'")
                
                try:
                    response = await client.get(
                        "https://www.googleapis.com/books/v1/volumes",
                        params={
                            "q": query,
                            "maxResults": 5,  # Get multiple results to find best match
                            "printType": "books"
                        }
                    )
                    
                    logger.debug(f"Strategy {i+1} response: {response.status_code}")
                    
                    if response.status_code == 200:
                        data = response.json()
                        items = data.get("items", [])
                        logger.debug(f"Strategy {i+1} returned {len(items)} items")
                        
                        # Try to find a cover from these results
                        cover_bytes = await _find_best_cover_from_results(items, clean_title, clean_author, client)
                        
                        if cover_bytes:
                            logger.info(f"Found cover using strategy {i+1} ({len(cover_bytes)} bytes)")
                            return Response(
                                content=cover_bytes,
                                media_type="image/jpeg",
                                headers={
                                    "Cache-Control": "public, max-age=86400",
                                    "Content-Length": str(len(cover_bytes))
                                }
                            )
                    
                except httpx.TimeoutException:
                    logger.debug(f"Strategy {i+1} timed out")
                    continue
                except Exception as e:
                    logger.debug(f"Strategy {i+1} error: {e}")
                    continue
        
        # 5️⃣ No cover found is expected behavior, not an error
        logger.debug(f"No cover found for '{clean_title}' by '{clean_author}' after trying all strategies")
        raise HTTPException(status_code=404, detail="Cover not found")
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error getting ebook cover {ebook_id}: {e}")
        import traceback
        logger.error(f"Cover fetch traceback: {traceback.format_exc()}")
        raise HTTPException(status_code=500, detail="Error getting ebook cover")


def _normalize_book_title(title: str) -> str:
    """Normalize book title for Google Books search."""
    if not title:
        return ""
    
    # 1️⃣ Strip series names and volume numbers
    # Handle patterns like:
    # "Series Name - 07 - Book Title" -> "Book Title"
    # "Series Name 02 - Book Title" -> "Book Title"
    # "Series Name #3 - Book Title" -> "Book Title"
    
    # Pattern 1: "Series - Number - Title"
    series_pattern1 = r'^(.+?)\s*-\s*\d+\s*-\s*(.+)$'
    match = re.match(series_pattern1, title)
    if match:
        return match.group(2).strip()
    
    # Pattern 2: "Series Number - Title"  
    series_pattern2 = r'^(.+?)\s+\d+\s*-\s*(.+)$'
    match = re.match(series_pattern2, title)
    if match:
        return match.group(2).strip()
    
    # Pattern 3: "Series #Number - Title"
    series_pattern3 = r'^(.+?)\s*#\d+\s*-\s*(.+)$'
    match = re.match(series_pattern3, title)
    if match:
        return match.group(2).strip()
    
    # Pattern 4: Remove leading numbers and dashes
    # "01 - Title" -> "Title"
    number_pattern = r'^\d+\s*-\s*(.+)$'
    match = re.match(number_pattern, title)
    if match:
        return match.group(1).strip()
    
    # Clean up common filename artifacts
    clean_title = title
    
    # Remove file extensions
    clean_title = re.sub(r'\.(epub|pdf|mobi|azw3?)$', '', clean_title, flags=re.IGNORECASE)
    
    # Remove year in parentheses at the end
    clean_title = re.sub(r'\s*\(\d{4}\)\s*$', '', clean_title)
    
    # Remove extra whitespace and normalize
    clean_title = re.sub(r'\s+', ' ', clean_title).strip()
    
    return clean_title


def _normalize_author_name(author: str) -> str:
    """Normalize author name for Google Books search."""
    if not author:
        return ""
    
    # 2️⃣ Remove parenthetical aliases
    # "Maxime J. Durand (Void Herald)" -> "Maxime J. Durand"
    clean_author = re.sub(r'\s*\([^)]+\)\s*', '', author)
    
    # Remove common suffixes that might confuse search
    clean_author = re.sub(r'\s*,?\s*(Jr\.?|Sr\.?|III?|IV)\s*$', '', clean_author, flags=re.IGNORECASE)
    
    # Clean up extra whitespace
    clean_author = re.sub(r'\s+', ' ', clean_author).strip()
    
    return clean_author


async def _find_best_cover_from_results(items: list, target_title: str, target_author: str, client) -> Optional[bytes]:
    """Find the best cover image from Google Books search results."""
    
    for i, item in enumerate(items):
        volume_info = item.get("volumeInfo", {})
        book_title = volume_info.get("title", "").lower()
        book_authors = volume_info.get("authors", [])
        
        logger.debug(f"  Item {i+1}: '{book_title}' by {book_authors}")
        
        # Check if this is a reasonable match
        title_match = False
        if target_title:
            title_match = (target_title.lower() in book_title or 
                          book_title in target_title.lower() or
                          # Fuzzy match for partial titles
                          any(word in book_title for word in target_title.lower().split() if len(word) > 3))
        
        author_match = False
        if target_author and book_authors:
            author_match = any(
                target_author.lower() in author.lower() or 
                author.lower() in target_author.lower()
                for author in book_authors
            )
        
        # Use this result if it's a good match or if it's the first result and we have no better options
        if title_match or author_match or i == 0:
            image_links = volume_info.get("imageLinks", {})
            logger.debug(f"    Available image links: {list(image_links.keys())}")
            
            # Get the best available image URL
            cover_url = (image_links.get("large") or 
                        image_links.get("medium") or 
                        image_links.get("small") or 
                        image_links.get("thumbnail"))
            
            if cover_url:
                # Convert to HTTPS if needed
                if cover_url.startswith('http:'):
                    cover_url = cover_url.replace('http:', 'https:')
                
                logger.debug(f"    Trying to fetch cover: {cover_url}")
                
                try:
                    # Fetch the actual image
                    img_response = await client.get(cover_url, timeout=10.0)
                    if img_response.status_code == 200 and len(img_response.content) > 1000:  # Ensure it's a real image
                        logger.debug(f"    Successfully fetched cover ({len(img_response.content)} bytes)")
                        return img_response.content
                    else:
                        logger.debug(f"    Cover fetch failed: {img_response.status_code}, {len(img_response.content) if img_response.status_code == 200 else 0} bytes")
                except Exception as e:
                    logger.debug(f"    Cover fetch error: {e}")
                    continue
    
    return None

@app.post("/api/ebooks/{ebook_id}/send-to-kindle")
async def send_ebook_to_kindle(ebook_id: int, request_data: dict):
    """Send an ebook to Kindle via email."""
    from email_service import send_to_kindle

    try:
        kindle_email = request_data.get("kindle_email", "").strip()
        if not kindle_email or "@kindle.com" not in kindle_email:
            raise HTTPException(status_code=400, detail="A valid @kindle.com email address is required")

        db = get_database()
        ebook = db.get_ebook_by_id(ebook_id)
        if not ebook or not _inside(config.ebook_path, ebook.file_path):
            raise HTTPException(status_code=404, detail="Ebook not found")

        if not os.path.exists(ebook.file_path):
            raise HTTPException(status_code=404, detail="Ebook file not found on disk")

        # Run blocking SMTP in thread pool
        result = await asyncio.get_running_loop().run_in_executor(
            None, send_to_kindle, ebook.file_path, kindle_email
        )

        if result["success"]:
            return {"status": "success", "message": result["message"]}
        else:
            raise HTTPException(status_code=500, detail=result["error"])

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error in send_ebook_to_kindle: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")

@app.get("/", response_class=HTMLResponse)
async def root(request: Request):
    """Main dashboard page."""
    return templates.TemplateResponse("dashboard.html", {"request": request})

@app.get("/library", response_class=HTMLResponse)
async def library_page(request: Request):
    """Unified library page for audiobooks and ebooks."""
    return templates.TemplateResponse("library.html", {"request": request})

@app.get("/ebooks")
async def ebooks_page():
    return RedirectResponse(url="/library")


@app.get("/api/features")
async def features():
    """What optional features are switched on, for the web pages."""
    return {"send_to_kindle": config.email_configured, "kindle_sender": config.from_email if config.email_configured else ""}


@app.post("/api/library/scan")
async def scan_library():
    """Rescan the audiobook and ebook folders."""
    try:
        result = await asyncio.get_running_loop().run_in_executor(None, get_media_scanner().update_database)
        return {"status": "success", "result": result}
    except Exception as e:
        logger.error(f"Library scan failed: {e}")
        raise HTTPException(status_code=500, detail="Library scan failed")


if __name__ == "__main__":
    import uvicorn
    config = get_config()
    uvicorn.run(
        "main:app",
        host=config.host,
        port=config.port,
        log_level=config.log_level.lower(),
        reload=False,
        proxy_headers=True,
        forwarded_allow_ips="*",
    )