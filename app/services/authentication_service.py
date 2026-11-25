from app.config.settings import Settings
from app.core.security import token_matches


class AuthenticationService:
    def __init__(self, settings: Settings):
        self.settings = settings

    def authenticate_development_key(self, token: str) -> bool:
        return token_matches(token, self.settings.denivapx_api_key)
