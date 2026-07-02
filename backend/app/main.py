import importlib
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


def _runtime_import_status(module_name: str) -> dict:
    try:
        module = importlib.import_module(module_name)
    except Exception as exc:
        return {
            "available": False,
            "error": f"{type(exc).__name__}: {exc}",
        }
    return {
        "available": True,
        "version": getattr(module, "__version__", None),
    }


@app.get("/health/runtime")
async def runtime_health_check():
    project_root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
    if os.name == "nt":
        venv_python = os.path.join(project_root, "venv", "Scripts", "python.exe")
    else:
        venv_python = os.path.join(project_root, "venv", "bin", "python")
    paddle_status = _runtime_import_status("paddle")
    paddleocr_status = _runtime_import_status("paddleocr")
    pymupdf_status = _runtime_import_status("fitz")
    return {
        "status": "ok",
        "python_executable": sys.executable,
        "expected_venv_python": venv_python,
        "using_expected_venv": os.path.abspath(sys.executable).lower() == os.path.abspath(venv_python).lower(),
        "has_pymupdf": pymupdf_status["available"],
        "pymupdf": pymupdf_status,
        "has_paddleocr": paddleocr_status["available"],
        "paddleocr": paddleocr_status,
        "has_paddle": paddle_status["available"],
        "paddle": paddle_status,
        "paddlex_cache": os.environ.get("PADDLE_PDX_CACHE_HOME"),
    }
