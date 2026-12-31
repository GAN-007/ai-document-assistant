"""Run with: uvicorn rag_copilot.app:app --host 127.0.0.1 --port 8081."""
import os
import threading
from collections import OrderedDict, defaultdict, deque
from pathlib import Path
from time import monotonic

from fastapi import FastAPI, Depends, File, UploadFile, HTTPException, Request, Response
from fastapi.responses import FileResponse
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from pydantic import BaseModel, Field
from starlette.staticfiles import StaticFiles

from .retrieval import HybridIndex
from .embeddings import LocalOllamaEmbeddings
from .store import Store, MAX_BYTES

class Credentials(BaseModel):
    email: str=Field(min_length=3,max_length=254)
    password: str=Field(min_length=1,max_length=128)

class Question(BaseModel):
    question: str=Field(min_length=3,max_length=2000)
    review: bool=False
    k: int=Field(default=5,ge=1,le=20)

class Decision(BaseModel):
    status: str=Field(pattern="^(approved|rejected)$")
    rationale: str=Field(min_length=1,max_length=1000)

def create_app(db_path: str|None=None):
    app=FastAPI(title="Document Intelligence Copilot",version="1.0.0",
      description="Offline evidence-grounded hybrid retrieval; tenant-scoped documents, citations and review.")
    store=Store(db_path or os.environ.get("RAG_DB_PATH","./rag-copilot.db"))
    app.state.store=store
    model=os.environ.get("RAG_EMBEDDING_MODEL")
    embedder=LocalOllamaEmbeddings(model) if model else None
    bearer=HTTPBearer(auto_error=False)
    cache=OrderedDict()
    cache_lock=threading.RLock()
    rates=OrderedDict()
    static=Path(__file__).parent/"static"
    app.mount("/assets",StaticFiles(directory=static),name="assets")
    def owner(auth:HTTPAuthorizationCredentials|None=Depends(bearer)):
        oid=store.authenticate(auth.credentials if auth else None)
        if not oid: raise HTTPException(401,"Authentication required",headers={"WWW-Authenticate":"Bearer"})
        return oid

    def throttle(request,route):
        # Local single-process protection; use reverse-proxy distributed,
        # identity-aware throttling for multi-worker deployment.
        ip=request.client.host if request.client else "unknown"
        key=(ip,route)
        with cache_lock:
            current=monotonic()
            q=rates.setdefault(key,deque())
            while q and current-q[0]>60: q.popleft()
            if len(q)>=12: raise HTTPException(429,"Too many requests. Retry after one minute.")
            q.append(current)
            rates.move_to_end(key)
            while len(rates)>2048: rates.popitem(last=False)

    def index(oid):
        chunks=store.chunks(oid)
        fingerprint=tuple(c.id for c in chunks)
        with cache_lock:
            saved=cache.get(oid)
            if saved and saved[0]==fingerprint:
                cache.move_to_end(oid);return saved[1]
            built=HybridIndex(chunks,embedder)
            cache[oid]=(fingerprint,built)
            cache.move_to_end(oid)
            while len(cache)>16: cache.popitem(last=False)
            return built

    @app.middleware("http")
    async def safe_headers(request,call_next):
        if request.method in ("POST","PUT"):
            try: too_large=int(request.headers.get("content-length","0")) > MAX_BYTES+65536
            except ValueError: too_large=True
            if too_large: return Response("Request too large",status_code=413)
        response=await call_next(request)
        response.headers["X-Content-Type-Options"]="nosniff"
        response.headers["Referrer-Policy"]="no-referrer"
        response.headers["Cache-Control"]="no-store"
        response.headers["X-Frame-Options"]="DENY"
        if not request.url.path.startswith(("/docs","/redoc")):
            response.headers["Content-Security-Policy"]="default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
        return response

    @app.get("/",include_in_schema=False)
    def home(): return FileResponse(static/"index.html")

    @app.get("/health")
    def health(): return {"status":"healthy","retrieval":"bm25+ollama+reranker" if embedder else "bm25+lsa+reranker","answer_mode":"extractive"}

    @app.post("/api/auth/register",status_code=201)
    def register(body:Credentials,request:Request):
        throttle(request,"register")
        try: store.register(body.email,body.password)
        except ValueError as e: raise HTTPException(400,str(e)) from None
        return {"registered":True}

    @app.post("/api/auth/login")
    def login(body:Credentials,request:Request):
        throttle(request,"login")
        token=store.login(body.email,body.password)
        if not token: raise HTTPException(401,"Invalid credentials")
        return {"access_token":token,"token_type":"bearer","expires_in":3600}

    @app.post("/api/auth/logout")
    def logout(auth:HTTPAuthorizationCredentials=Depends(bearer),oid=Depends(owner)):
        store.logout(auth.credentials,oid)
        return {"logged_out":True}

    @app.get("/api/documents")
    def documents(oid=Depends(owner)): return store.documents(oid)

    @app.post("/api/documents",status_code=201)
    def upload(file:UploadFile=File(...),oid=Depends(owner)):
        try:
            data=file.file.read(MAX_BYTES+1)
            with cache_lock:
                result=store.add(oid,file.filename or "",data,file.content_type)
                cache.pop(oid,None)
            return result
        except (ValueError,UnicodeError): raise HTTPException(400,"Unsupported, malformed or oversized document, or tenant quota reached.") from None
        except Exception: raise HTTPException(422,"Unable to extract document safely.") from None
        finally: file.file.close()

    @app.delete("/api/documents/{doc_id}")
    def delete(doc_id:str,oid=Depends(owner)):
        with cache_lock:
            if not store.delete(oid,doc_id): raise HTTPException(404,"Document not found")
            cache.pop(oid,None)
        return {"deleted":True}

    @app.post("/api/query")
    def query(body:Question,oid=Depends(owner)):
        start=monotonic()
        try:
            with cache_lock:
                result=index(oid).answer(body.question,body.k)
                result["answer_mode"]="extractive"
                if body.review or result["status"]=="needs_review":
                    result["review_id"]=store.add_review(oid,body.question,result)
                with store.tx(True) as db: store.log(db,oid,"query_"+result["status"],None)
        except RuntimeError:
            raise HTTPException(503,"Local retrieval failed; no answer produced") from None
        result["latency_ms"]=round((monotonic()-start)*1000,3)
        return result

    @app.get("/api/reviews")
    def reviews(oid=Depends(owner)): return store.reviews(oid)

    @app.post("/api/reviews/{review_id}")
    def review(review_id:str,body:Decision,oid=Depends(owner)):
        if not store.review(oid,review_id,body.status,body.rationale): raise HTTPException(404,"Pending review not found")
        return {"status":body.status,"external_action":False}

    @app.get("/api/audit")
    def audit(oid=Depends(owner)): return store.audit(oid)
    return app

app=create_app()
