"""Central config loaded from .env (with safe defaults so the demo always starts)."""
import os

from dotenv import load_dotenv

load_dotenv()

OLLAMA_URL = os.getenv("OLLAMA_URL") or "http://localhost:11434"
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL") or "qwen3:8b"
LLM_API_BASE_URL = os.getenv("LLM_API_BASE_URL") or ""
LLM_API_MODEL = os.getenv("LLM_API_MODEL") or ""
LLM_API_KEY = os.getenv("LLM_API_KEY") or ""
