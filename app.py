"""Local demo for the Zhihu Hackathon S3 pre-sprint scaffold.

Run: python app.py
Open: http://127.0.0.1:8791/
"""

from __future__ import annotations

import os
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from zhihu_s3.pipeline import list_cases, run_case
from zhihu_s3.rubric import REGISTER_URL, weight_sum, PRELIMINARY, FINAL

ROOT = Path(__file__).resolve().parent
WEB = ROOT / "web"
PORT = int(os.environ.get("PORT", "8791"))

app = FastAPI(title="对照台 CiteSplit", version="0.1.0")


class RunBody(BaseModel):
    caseId: str = Field(min_length=1, max_length=64)


@app.get("/api/health")
def health() -> dict:
    return {
        "ok": True,
        "product": "对照台",
        "track": "AI × 知识与探索",
        "mode": "offline-corpus",
        "registerUrl": REGISTER_URL,
        "preliminaryWeights": weight_sum(PRELIMINARY),
        "finalWeights": weight_sum(FINAL),
    }


@app.get("/api/cases")
def cases() -> list[dict]:
    return list_cases()


@app.post("/api/run")
def run(body: RunBody) -> dict:
    try:
        return run_case(body.caseId)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=f"unknown case: {body.caseId}") from exc


@app.get("/")
def index() -> FileResponse:
    return FileResponse(WEB / "index.html")


@app.get("/docs/architecture.svg")
def architecture() -> FileResponse:
    return FileResponse(ROOT / "docs" / "architecture.svg", media_type="image/svg+xml")


app.mount("/static", StaticFiles(directory=str(WEB)), name="static")


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=PORT)
