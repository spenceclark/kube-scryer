"""Which model answers, and where it runs: provider, endpoint, token variable and model name.

The token itself is never stored, shown or logged. Only the name of its environment variable is.
"""

import re
from typing import Literal, Self
from urllib.parse import urlsplit

import httpx2
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from pydantic_ai.models import Model
from pydantic_ai.models.anthropic import AnthropicModel, AnthropicModelSettings
from pydantic_ai.models.google import GoogleModel
from pydantic_ai.models.ollama import OllamaModel
from pydantic_ai.models.openai import OpenAIChatModel, OpenAIResponsesModel
from pydantic_ai.models.openrouter import OpenRouterModel
from pydantic_ai.providers.anthropic import AnthropicProvider
from pydantic_ai.providers.google import GoogleProvider
from pydantic_ai.providers.ollama import OllamaProvider
from pydantic_ai.providers.openai import OpenAIProvider
from pydantic_ai.providers.openrouter import OpenRouterProvider
from pydantic_ai.settings import ModelSettings

from kubescryer.config import read_env

type ProviderName = Literal["anthropic", "openai", "google", "openrouter", "ollama"]

# Sent where no token is needed. Without one, Pydantic AI would look for a token by itself and send
# what it finds, such as OLLAMA_API_KEY, to whatever the endpoint is.
NO_TOKEN = "not-set"


class Preset(BaseModel):
    """What the Settings page fills in for a provider."""

    provider: ProviderName
    label: str
    endpoint: str
    token_env: str


PRESETS = [
    Preset(
        provider="anthropic",
        label="Anthropic",
        endpoint="https://api.anthropic.com",
        token_env="ANTHROPIC_API_KEY",
    ),
    Preset(
        provider="openai",
        label="OpenAI",
        endpoint="https://api.openai.com/v1",
        token_env="OPENAI_API_KEY",
    ),
    Preset(
        provider="google",
        label="Google",
        endpoint="https://generativelanguage.googleapis.com",
        token_env="GEMINI_API_KEY",
    ),
    Preset(
        provider="openrouter",
        label="OpenRouter",
        endpoint="https://openrouter.ai/api/v1",
        token_env="OPENROUTER_API_KEY",
    ),
    Preset(
        provider="ollama",
        label="Ollama (local)",
        endpoint="http://127.0.0.1:11434/v1",
        token_env="",
    ),
]
BY_NAME = {preset.provider: preset for preset in PRESETS}


class MissingTokenError(Exception):
    pass


class Inference(BaseModel):
    model_config = ConfigDict(frozen=True, str_strip_whitespace=True)

    provider: ProviderName
    endpoint: str = Field(max_length=500)
    token_env: str = Field(max_length=200)
    model: str = Field(min_length=1, max_length=200)

    @classmethod
    def parse(cls, name: str) -> Self:
        """From "provider:model", with the provider's own endpoint and token variable."""
        provider, _, model = name.partition(":")
        preset = next((p for p in PRESETS if p.provider == provider), None)
        if preset is None or not model:
            known = ", ".join(BY_NAME)
            raise ValueError(f"{name!r} is not PROVIDER:MODEL with one of these providers: {known}")
        return cls(
            provider=preset.provider,
            endpoint=preset.endpoint,
            token_env=preset.token_env,
            model=model,
        )

    @field_validator("endpoint")
    @classmethod
    def check_endpoint(cls, value: str) -> str:
        try:
            url = urlsplit(value)
            valid = url.scheme in {"http", "https"} and bool(url.hostname) and url.port != 0
        except ValueError:
            valid = False
        else:
            # A token in the address would be stored and shown.
            valid = valid and not (url.username or url.password or url.query or url.fragment)
        if not valid or re.search(r"\s", value):
            raise ValueError("The endpoint must be an address such as https://host/v1")
        return value.rstrip("/")

    @field_validator("token_env")
    @classmethod
    def _token_env(cls, value: str) -> str:
        if value and not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", value):
            # Not repeated in the message: it may be the token itself, pasted into the wrong field.
            raise ValueError("Give the name of an environment variable, not the token itself")
        return value

    @model_validator(mode="after")
    def _has_token(self) -> Self:
        if not self.token_env and self.provider != "ollama" and not self.custom_endpoint:
            raise ValueError("This provider needs the name of the variable that holds its token")
        if self.provider == "openrouter" and "/" not in self.model:
            raise ValueError("OpenRouter model names look like vendor/model")
        return self

    @property
    def custom_endpoint(self) -> bool:
        return self.endpoint != BY_NAME[self.provider].endpoint

    @property
    def label(self) -> str:
        """Names the model in runs, prices and consent. Another endpoint is another recipient of
        the data, so it is part of the name."""
        where = f" at {self.endpoint}" if self.custom_endpoint else ""
        return f"{self.provider}:{self.model}{where}"

    def token(self) -> str | None:
        """The token, NO_TOKEN when none is needed, or None when the variable is not set."""
        return read_env(self.token_env) if self.token_env else NO_TOKEN

    def build(self, http: httpx2.AsyncClient | None = None) -> Model:
        """The provider's own client, sending through `http` when it is given."""
        token = self.token()
        if token is None:
            raise MissingTokenError(f"The environment variable {self.token_env} is not set")
        name, url = self.model, self.endpoint
        match self.provider:
            case "anthropic":
                return AnthropicModel(
                    name, provider=AnthropicProvider(api_key=token, base_url=url, http_client=http)
                )
            case "google":
                return GoogleModel(
                    name, provider=GoogleProvider(api_key=token, base_url=url, http_client=http)
                )
            case "openrouter":
                return OpenRouterModel(
                    name, provider=OpenRouterProvider(api_key=token, base_url=url, http_client=http)
                )
            case "ollama":
                return OllamaModel(
                    name, provider=OllamaProvider(api_key=token, base_url=url, http_client=http)
                )
            case "openai":
                provider = OpenAIProvider(api_key=token, base_url=url, http_client=http)
                if self.custom_endpoint:  # few compatible servers have the Responses API
                    return OpenAIChatModel(name, provider=provider)
                return OpenAIResponsesModel(name, provider=provider)

    def settings(self) -> ModelSettings:
        """Parallel calls off, so sections appear as data arrives; caching on where offered."""
        if self.provider == "anthropic":
            return AnthropicModelSettings(
                parallel_tool_calls=False,
                anthropic_cache_tool_definitions=True,
                anthropic_cache_instructions=True,
                anthropic_cache=True,
            )
        if self.provider == "google":  # it has no switch for parallel calls
            return ModelSettings(cache=True)
        return ModelSettings(parallel_tool_calls=False, cache=True)
