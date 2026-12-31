"""Durable SQLite store with all reads/writes constrained to verified session owner."""
import contextlib
import hashlib
import hmac
import io
import json
import os
import re
import secrets
import sqlite3
import time
import uuid
import zipfile
from pathlib import Path
from typing import Iterator

from .retrieval import Chunk, INJECTION

MAX_BYTES=5*1024*1024
MAX_TEXT=250_000
MAX_CHUNKS=1000
MAX_DOCS=100
SESSION_TTL=3600
PBKDF2_ROUNDS=600_000
SCHEMA="""
CREATE TABLE IF NOT EXISTS users(id TEXT PRIMARY KEY, email TEXT UNIQUE NOT NULL, salt BLOB NOT NULL, password BLOB NOT NULL);
CREATE TABLE IF NOT EXISTS sessions(token_hash TEXT PRIMARY KEY, owner TEXT NOT NULL REFERENCES users(id), expires INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS sessions_owner ON sessions(owner);
CREATE TABLE IF NOT EXISTS documents(id TEXT PRIMARY KEY, owner TEXT NOT NULL REFERENCES users(id), filename TEXT NOT NULL,
 sha256 TEXT NOT NULL, created INTEGER NOT NULL, UNIQUE(owner,sha256));
CREATE INDEX IF NOT EXISTS docs_owner ON documents(owner);
CREATE TABLE IF NOT EXISTS chunks(id TEXT PRIMARY KEY, document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
 owner TEXT NOT NULL REFERENCES users(id), locator TEXT NOT NULL, start INTEGER NOT NULL, end INTEGER NOT NULL, text TEXT NOT NULL, quarantined INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS chunks_owner ON chunks(owner);
CREATE TABLE IF NOT EXISTS reviews(id TEXT PRIMARY KEY, owner TEXT NOT NULL REFERENCES users(id), question TEXT NOT NULL,
 result TEXT NOT NULL, status TEXT NOT NULL CHECK(status IN ('pending','approved','rejected')), reason TEXT,
 created INTEGER NOT NULL, decided INTEGER);
CREATE INDEX IF NOT EXISTS reviews_owner ON reviews(owner);
CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY, owner TEXT NOT NULL, action TEXT NOT NULL, object_id TEXT, created INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS audit_owner ON audit(owner);
"""
def digest(data: bytes) -> str: return hashlib.sha256(data).hexdigest()
def now() -> int: return int(time.time())
def identity() -> str: return uuid.uuid4().hex

class Store:
    def __init__(self, path: str):
        self.path=path
        Path(path).parent.mkdir(parents=True,exist_ok=True)
        with self.tx() as db:
            db.executescript(SCHEMA)
        os.chmod(path,0o600)

    @contextlib.contextmanager
    def tx(self, write=False):
        db=sqlite3.connect(self.path,timeout=10)
        db.row_factory=sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA busy_timeout=10000")
        try:
            if write: db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def register(self,email,password):
        email=email.strip().lower()
        if not re.fullmatch(r"[^\s@]{1,120}@[^\s@.]+(?:\.[^\s@.]+)+",email) or not 12<=len(password)<=128:
            raise ValueError("Use a valid email and a 12–128 character password.")
        salt=secrets.token_bytes(16)
        hashed=hashlib.pbkdf2_hmac("sha256",password.encode(),salt,PBKDF2_ROUNDS)
        owner=identity()
        with self.tx(True) as db:
            try: db.execute("INSERT INTO users VALUES (?,?,?,?)",(owner,email,salt,hashed))
            except sqlite3.IntegrityError: raise ValueError("Cannot register account.") from None
            self.log(db,owner,"registered",owner)
        return owner

    def login(self,email,password):
        if not 1<=len(password)<=128: return None
        with self.tx() as db:
            row=db.execute("SELECT * FROM users WHERE email=?",(email.strip().lower(),)).fetchone()
        salt=row["salt"] if row else b"\x00"*16
        expected=row["password"] if row else b"\x00"*32
        actual=hashlib.pbkdf2_hmac("sha256",password.encode(),salt,PBKDF2_ROUNDS)
        if not row or not hmac.compare_digest(actual,expected): return None
        token=secrets.token_urlsafe(32)
        with self.tx(True) as db:
            db.execute("DELETE FROM sessions WHERE expires<=?",(now(),))
            db.execute("INSERT INTO sessions VALUES(?,?,?)",(digest(token.encode()),row["id"],now()+SESSION_TTL))
            self.log(db,row["id"],"login",None)
        return token

    def authenticate(self,token):
        if not token or len(token)>128: return None
        with self.tx() as db:
            row=db.execute("SELECT owner FROM sessions WHERE token_hash=? AND expires>?",(digest(token.encode()),now())).fetchone()
            return row["owner"] if row else None

    def logout(self,token,owner):
        with self.tx(True) as db:
            db.execute("DELETE FROM sessions WHERE token_hash=? AND owner=?",(digest(token.encode()),owner))
            self.log(db,owner,"logout",None)

    @staticmethod
    def log(db,owner,action,obj):
        db.execute("INSERT INTO audit(owner,action,object_id,created) VALUES(?,?,?,?)",(owner,action,obj,now()))

    def add(self,owner,filename,data,kind):
        if len(data)>MAX_BYTES: raise ValueError("Document exceeds 5 MiB.")
        name=Path(filename.replace("\\","/")).name.strip()[:180]
        if not name: raise ValueError("Missing filename.")
        sha=digest(data)
        segments=extract(data,kind)
        chunks=[]
        for loc,text in segments:
            for start,end,quote in split_chunks(text):
                chunks.append((loc,start,end,quote,int(bool(INJECTION.search(quote)))))
        if not chunks: raise ValueError("No extractable text; scanned PDF requires OCR outside this service.")
        with self.tx(True) as db:
            existing=db.execute("SELECT id FROM documents WHERE owner=? AND sha256=?",(owner,sha)).fetchone()
            if existing: return dict(id=existing["id"],duplicate=True)
            total=db.execute("SELECT COUNT(*) FROM chunks WHERE owner=?",(owner,)).fetchone()[0]
            docs=db.execute("SELECT COUNT(*) FROM documents WHERE owner=?",(owner,)).fetchone()[0]
            if total+len(chunks)>MAX_CHUNKS or docs>=MAX_DOCS: raise ValueError("Tenant document/chunk quota reached.")
            doc_id=identity()
            db.execute("INSERT INTO documents VALUES(?,?,?,?,?)",(doc_id,owner,name,sha,now()))
            db.executemany("INSERT INTO chunks VALUES(?,?,?,?,?,?,?,?)",
                [(identity(),doc_id,owner,loc,start,end,t,flag) for loc,start,end,t,flag in chunks])
            self.log(db,owner,"document_ingested",doc_id)
        return dict(id=doc_id,duplicate=False,chunks=len(chunks),quarantined=sum(c[4] for c in chunks))

    def documents(self,owner):
        with self.tx() as db:
            return [dict(r) for r in db.execute("""SELECT d.id,d.filename,d.sha256,d.created,COUNT(c.id) AS chunks,
            COALESCE(SUM(c.quarantined),0) AS quarantined FROM documents d LEFT JOIN chunks c
            ON c.document_id=d.id AND c.owner=d.owner WHERE d.owner=? GROUP BY d.id ORDER BY d.created DESC""",(owner,))]

    def chunks(self,owner):
        with self.tx() as db:
            rows=db.execute("""SELECT c.id,c.document_id,d.filename AS name,d.sha256 AS digest,c.locator,c.start,c.end,c.text,
           c.quarantined FROM chunks c JOIN documents d ON d.id=c.document_id AND d.owner=c.owner WHERE c.owner=? ORDER BY c.id""",(owner,))
            return [Chunk(**dict(r)) for r in rows]

    def delete(self,owner,doc_id):
        with self.tx(True) as db:
            n=db.execute("DELETE FROM documents WHERE id=? AND owner=?",(doc_id,owner)).rowcount
            if n:
                # Review snapshots contain source excerpts and questions: remove all
                # related records when the user deletes the source.
                reviews=db.execute("SELECT id,result FROM reviews WHERE owner=?",(owner,)).fetchall()
                for r in reviews:
                    if any(c.get("document_id")==doc_id for c in json.loads(r["result"]).get("citations",[])):
                        db.execute("DELETE FROM reviews WHERE id=? AND owner=?",(r["id"],owner))
                self.log(db,owner,"document_deleted",doc_id)
            return bool(n)

    def add_review(self,owner,question,result):
        key=identity()
        with self.tx(True) as db:
            db.execute("INSERT INTO reviews(id,owner,question,result,status,created) VALUES (?,?,?,?,?,?)",
                       (key,owner,question,json.dumps(result,ensure_ascii=False),"pending",now()))
            self.log(db,owner,"review_queued",key)
        return key

    def reviews(self,owner):
        with self.tx() as db:
            out=[]
            for row in db.execute("SELECT id,question,result,status,reason,created,decided FROM reviews WHERE owner=? ORDER BY created DESC LIMIT 100",(owner,)):
                d=dict(row);d["result"]=json.loads(d["result"]);out.append(d)
            return out

    def review(self,owner,key,status,reason):
        if status not in ("approved","rejected") or not reason.strip(): raise ValueError("Decision and rationale required.")
        with self.tx(True) as db:
            n=db.execute("UPDATE reviews SET status=?,reason=?,decided=? WHERE id=? AND owner=? AND status='pending'",
                         (status,reason[:1000],now(),key,owner)).rowcount
            if n: self.log(db,owner,"review_"+status,key)
            return bool(n)

    def audit(self,owner):
        with self.tx() as db:
            return [dict(r) for r in db.execute("SELECT action,object_id,created FROM audit WHERE owner=? ORDER BY id DESC LIMIT 100",(owner,))]


def extract(data,kind):
    if kind=="text/plain":
        segments=[("text",data.decode("utf-8"))]
    elif kind=="application/pdf":
        from pypdf import PdfReader
        reader=PdfReader(io.BytesIO(data),strict=True)
        if reader.is_encrypted or len(reader.pages)>100: raise ValueError("Encrypted or over-100-page PDFs are unsupported.")
        segments=[]
        for i,page in enumerate(reader.pages):
            stream=page.get_contents()
            if stream and len(stream.get_data())>2_000_000: raise ValueError("PDF page stream too large.")
            segments.append((f"page {i+1}",page.extract_text() or ""))
    elif kind=="application/vnd.openxmlformats-officedocument.wordprocessingml.document":
        from docx import Document
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            if sum(i.file_size for i in z.infolist())>20*MAX_BYTES: raise ValueError("Expanded archive too large.")
        doc=Document(io.BytesIO(data))
        segments=[("paragraph "+str(i+1),p.text) for i,p in enumerate(doc.paragraphs)]
    else:
        raise ValueError("Only UTF-8 text, text-based PDF, and DOCX are supported for RAG.")
    if sum(len(t) for _,t in segments)>MAX_TEXT: raise ValueError("Extracted text exceeds limit.")
    return segments


def split_chunks(text):
    """Preserve source character offsets; bounded paragraph/sentence-like windows."""
    for match in re.finditer(r"[^\n]+",text):
        line=match.group()
        # Max 1200 characters with 120-character overlap, avoid splitting words.
        pos=0
        while pos<len(line):
            end=min(len(line),pos+1200)
            if end<len(line):
                boundary=line.rfind(" ",pos+800,end)
                if boundary>pos: end=boundary
            lo,hi=pos,end
            while lo<hi and line[lo].isspace(): lo+=1
            while hi>lo and line[hi-1].isspace(): hi-=1
            if hi>lo: yield match.start()+lo,match.start()+hi,line[lo:hi]
            if end==len(line): break
            pos=max(pos+1,end-120)
