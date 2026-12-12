"""CopilotAgent — Parts Ordering System (POS).

Flask blueprint providing AD-authenticated access to all 5 backend services.
Users must have ALL service permissions (API, CMD, DB, FILE, MSG) to access.
"""

from .routes import blueprint
