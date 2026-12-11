"""All settings in one place. Every value can be overridden with an env var."""
from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    sitemap_url: str = os.getenv(
        "BRAIN_SITEMAP_URL",
        "https://support.brilliantdirectories.com/support/sitemap.xml",
    )
    db_path: str = os.getenv(
        "BRAIN_DB",
        "/tmp/brain.sqlite3" if os.getenv("VERCEL") else "brain.sqlite3",
    )
    # Politeness: one request at a time, a pause between requests, back off on errors.
    crawl_delay_s: float = float(os.getenv("BRAIN_CRAWL_DELAY", "1.5"))
    crawl_concurrency: int = int(os.getenv("BRAIN_CRAWL_CONCURRENCY", "1"))
    max_retries: int = int(os.getenv("BRAIN_MAX_RETRIES", "4"))
    user_agent: str = os.getenv(
        "BRAIN_USER_AGENT", "KnowledgeBrainBot/1.0 (student capstone; polite crawler)"
    )
    # LLM backend: "gemini" (free tier, default), "claude", "ollama", or "fake" (tests).
    llm_provider: str = os.getenv("BRAIN_LLM", "gemini")
    gemini_model: str = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
    claude_model: str = os.getenv("CLAUDE_MODEL", "claude-haiku-5-5")
    ollama_model: str = os.getenv("OLLAMA_MODEL", "llama3.2-vision")
    ollama_url: str = os.getenv("OLLAMA_URL", "http://localhost:11434")
    embed_model: str = os.getenv("BRAIN_EMBED_MODEL", "BAAI/bge-small-en-v1.5")
    # Answering
    top_k: int = int(os.getenv("BRAIN_TOP_K", "5"))
    min_score: float = float(os.getenv("BRAIN_MIN_SCORE", "0.55"))
    chunk_chars: int = int(os.getenv("BRAIN_CHUNK_CHARS", "1200"))
    max_images_per_page: int = int(os.getenv("BRAIN_MAX_IMAGES", "6"))


def get_settings() -> Settings:
    return Settings()
