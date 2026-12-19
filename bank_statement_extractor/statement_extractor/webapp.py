"""Local review screen. Runs on 127.0.0.1 only; nothing is uploaded anywhere or stored after you close it."""
from __future__ import annotations

import os
import shutil
import tempfile
import threading
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import APIRouter, FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, Response
from pydantic import BaseModel

from .export import write_csv, write_xlsx
from .pipeline import extract_statement
from .validation import parse_amount, parse_date

router = APIRouter()          # mounted by the standalone app below, or by a host app under its own prefix
JOBS: dict = {}


def cleanup_jobs():
    for job in JOBS.values():
        folder = Path(job["folder"])
        if folder.exists():
            shutil.rmtree(folder)
    JOBS.clear()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    yield
    cleanup_jobs()


app = FastAPI(title="Bank Statement Extractor", lifespan=lifespan)
STATIC = Path(__file__).parent / "static"
EDITABLE = {"post_date", "value_date", "payment_type", "name_role", "sender_name", "sender_uid", "bank_code", "ifsc",
            "account_identifier", "transaction_id", "cheque_number", "direction", "flat_number", "purpose", "remark"}


def _job(job_id):
    if job_id not in JOBS:
        raise HTTPException(404, "Unknown job")
    return JOBS[job_id]


def _serialize(t):
    d = t.to_dict()
    d["issues"] = [vars(i) for i in t.issues]
    d["raw_ocr"] = {"candidates": t.raw_ocr.get("description_candidates", []), "vote": t.raw_ocr.get("ocr_vote", "")}
    return d


@router.post("/extract")
async def extract(file: UploadFile = File(...)):
    name = file.filename or "statement"
    if not name.lower().endswith((".pdf", ".xlsx", ".xlsm")):
        raise HTTPException(400, "Upload a PDF or .xlsx statement.")
    data = await file.read()
    if not data:
        raise HTTPException(400, "The file is empty.")
    job_id = uuid.uuid4().hex[:12]
    folder = tempfile.mkdtemp(prefix="stmt_")
    path = os.path.join(folder, "upload" + os.path.splitext(name)[1].lower())
    Path(path).write_bytes(data)
    job = JOBS[job_id] = {"id": job_id, "filename": name, "status": "running", "progress": 0, "message": "Starting...", "result": None, "folder": folder}

    def work():
        try:
            def prog(i, n, msg):
                job.update(progress=round(100 * i / n), message=msg)
            job["result"] = extract_statement(path, progress=prog)
            job.update(status="done", progress=100, message="Finished")
        except Exception as exc:
            job.update(status="error", message=str(exc))
        finally:
            try:
                os.remove(path)          # the uploaded statement is not kept
            except OSError:
                pass
    threading.Thread(target=work, daemon=True).start()
    return {"job_id": job_id}


@router.get("/jobs/{job_id}")
def status(job_id: str):
    j = _job(job_id)
    out = {k: j[k] for k in ("id", "filename", "status", "progress", "message")}
    if j["result"]:
        out["meta"] = j["result"].meta
    return out


@router.get("/jobs/{job_id}/transactions")
def transactions(job_id: str):
    j = _job(job_id)
    if not j["result"]:
        raise HTTPException(409, "Extraction not finished")
    return [_serialize(t) for t in j["result"].transactions]


class Edit(BaseModel):
    fields: dict = {}
    amount: str | None = None
    reviewed: bool | None = None


@router.patch("/jobs/{job_id}/transactions/{row}")
def edit(job_id: str, row: int, body: Edit):
    j = _job(job_id)
    t = next((x for x in j["result"].transactions if x.row_number == row), None)
    if not t:
        raise HTTPException(404, "Unknown row")
    for key, value in body.fields.items():
        if key not in EDITABLE:
            raise HTTPException(400, f"Field '{key}' cannot be edited (the original description is never changed).")
        if key in ("post_date", "value_date"):
            parsed = parse_date(value) if value else None
            if value and not parsed:
                raise HTTPException(400, f"{key}: use dd-mm-yyyy")
            current, new = getattr(t, key), parsed
        else:
            current, new = getattr(t, key), value
        if current != new:
            t.edited_fields.setdefault(key, str(current or ""))
            setattr(t, key, new)
    if body.amount is not None:
        amt, ok = parse_amount(body.amount)
        if amt is None or not ok:
            raise HTTPException(400, "Amount must look like 12,345.00")
        if amt != t.amount:
            t.edited_fields.setdefault("amount", str(t.amount or ""))
            t.amount = amt
    if body.reviewed is not None:
        t.reviewed = body.reviewed
    return _serialize(t)


@router.get("/jobs/{job_id}/rows/{row}/image")
def row_image(job_id: str, row: int):
    j = _job(job_id)
    png = j["result"].row_images.get(row)
    if not png:
        raise HTTPException(404, "No image for this row")
    return Response(png, media_type="image/png")


@router.get("/jobs/{job_id}/export.{ext}")
def export(job_id: str, ext: str):
    j = _job(job_id)
    if ext not in ("xlsx", "csv") or not j["result"]:
        raise HTTPException(404, "Not available")
    stem = Path(j["filename"]).stem + "_extracted"
    path = os.path.join(j["folder"], f"{stem}.{ext}")
    txs = j["result"].transactions
    (write_xlsx(path, txs, j["result"].meta, j["filename"]) if ext == "xlsx" else write_csv(path, txs))
    return FileResponse(path, filename=f"{stem}.{ext}")


app = FastAPI(title="Bank Statement Extractor", lifespan=lifespan)
app.include_router(router, prefix="/api")


@app.get("/", response_class=HTMLResponse)
def index():
    return (STATIC / "index.html").read_text(encoding="utf-8")
