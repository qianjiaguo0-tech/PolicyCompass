import importlib.util
import os
import sys

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.v1.router import api_router

app = FastAPI(title="PolicyCompass API", version="0.1.0", description="AI 政策罗盘后端服务")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(api_router)


@app.get("/health")
async def health_check():
    return {"status": "ok"}


@app.get("/health/runtime")
async def runtime_health_check():
    project_root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
    if os.name == "nt":
        venv_python = os.path.join(project_root, "venv", "Scripts", "python.exe")
    else:
        venv_python = os.path.join(project_root, "venv", "bin", "python")
    return {
        "status": "ok",
        "python_executable": sys.executable,
        "expected_venv_python": venv_python,
        "using_expected_venv": os.path.abspath(sys.executable).lower() == os.path.abspath(venv_python).lower(),
        "has_pymupdf": importlib.util.find_spec("fitz") is not None,
        "has_paddleocr": importlib.util.find_spec("paddleocr") is not None,
        "has_paddle": importlib.util.find_spec("paddle") is not None,
        "paddlex_cache": os.environ.get("PADDLE_PDX_CACHE_HOME"),
    }
