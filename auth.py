"""Authentication middleware for the audiobook RSS system."""

import base64
import logging
import hmac
import secrets
from typing import Optional
from fastapi import FastAPI, Request, HTTPException, status
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.responses import Response, RedirectResponse
from starlette.middleware.base import BaseHTTPMiddleware

from config import get_config

logger = logging.getLogger(__name__)

class AuthenticationMiddleware(BaseHTTPMiddleware):
    """Dual authentication middleware: HTTP Basic for RSS, Session for web."""
    
    def __init__(self, app, password: str):
        super().__init__(app)
        self.password = password
        self.security = HTTPBasic()
    
    async def dispatch(self, request: Request, call_next):
        """Process request with authentication check."""
        
        # Skip authentication for these paths
        if request.url.path in ["/health", "/login", "/api/login"]:
            return await call_next(request)
        
        # Skip authentication for static files
        if request.url.path.startswith("/static/"):
            return await call_next(request)
        
        # RSS feed endpoint - use HTTP Basic Auth only
        if request.url.path == "/podcast.xml":
            if not self._is_basic_authenticated(request):
                return self._create_basic_auth_response()
            return await call_next(request)
        
        # Audiobook files - allow HTTP Basic Auth for podcast apps
        if request.url.path.startswith(("/audiobooks/", "/audio/")):
            if self._is_basic_authenticated(request):
                return await call_next(request)
            # If no basic auth, check session (for web interface)
            if self._is_session_authenticated(request):
                return await call_next(request)
            # No valid auth - return 401 for podcast apps
            return self._create_basic_auth_response()
        
        # Web interface - check session first, then HTTP Basic Auth
        if self._is_session_authenticated(request) or self._is_basic_authenticated(request):
            response = await call_next(request)
            return response
        
        # Not authenticated - redirect to login page
        return RedirectResponse(url="/login", status_code=status.HTTP_303_SEE_OTHER)
    
    def _is_basic_authenticated(self, request: Request) -> bool:
        """Check if request has valid HTTP Basic Auth."""
        auth_header = request.headers.get("Authorization")
        
        if not auth_header or not auth_header.startswith("Basic "):
            return False
        
        try:
            encoded_credentials = auth_header[6:]
            decoded_credentials = base64.b64decode(encoded_credentials).decode('utf-8')
            username, password = decoded_credentials.split(':', 1)
            
            if hmac.compare_digest(password.encode(), self.password.encode()):
                logger.debug(f"Basic auth successful for user: {username}")
                return True
            else:
                logger.warning(f"Basic auth failed for user: {username}")
                return False
                
        except Exception as e:
            logger.warning(f"Basic auth error: {e}")
            return False
    
    def _is_session_authenticated(self, request: Request) -> bool:
        """Check if request has valid session cookie."""
        session_token = request.cookies.get("earbook_session")
        
        if not session_token:
            return False
        
        # Check if session is valid
        if session_auth.is_valid_session(session_token):
                        return True
        
        return False
    
    def _create_basic_auth_response(self) -> Response:
        """Create HTTP Basic Auth required response."""
        return Response(
            content="Authentication required",
            status_code=status.HTTP_401_UNAUTHORIZED,
            headers={
                "WWW-Authenticate": 'Basic realm="Earbook RSS Feed"'
            }
        )


def setup_auth_middleware(app: FastAPI) -> None:
    """Set up authentication middleware for the FastAPI app."""
    config = get_config()
    
    logger.info("Setting up authentication middleware")
    app.add_middleware(AuthenticationMiddleware, password=config.password)


def verify_credentials(credentials: HTTPBasicCredentials) -> bool:
    """Verify HTTP Basic credentials."""
    config = get_config()
    return hmac.compare_digest(credentials.password.encode(), config.password.encode())


def get_current_user(credentials: HTTPBasicCredentials) -> str:
    """Get current authenticated user."""
    if not verify_credentials(credentials):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid authentication credentials",
            headers={"WWW-Authenticate": "Basic"},
        )
    return credentials.username


# Session-based authentication for web interface
class SessionAuth:
    """Simple session-based authentication for web interface."""
    
    def __init__(self):
        self.sessions = set()  # In production, use Redis or database
    
    def create_session(self, session_id: str) -> None:
        """Create a new session."""
        self.sessions.add(session_id)
        
    
    def is_valid_session(self, session_id: str) -> bool:
        """Check if session is valid."""
        return session_id in self.sessions
    
    def destroy_session(self, session_id: str) -> None:
        """Destroy a session."""
        self.sessions.discard(session_id)
        


# Global session manager
session_auth = SessionAuth()


def authenticate_password(password: str) -> bool:
    """Authenticate a password against the configured password."""
    config = get_config()
    return hmac.compare_digest(password.encode(), config.password.encode())