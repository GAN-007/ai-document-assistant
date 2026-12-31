"""Optional, explicitly configured local Ollama dense-retrieval adapter.
Never sends input outside the fixed loopback interface.
"""
import json
import re
import urllib.request
import urllib.error
import numpy as np
from sklearn.preprocessing import normalize

class LocalOllamaEmbeddings:
    def __init__(self,model):
        if not re.fullmatch(r"[A-Za-z0-9_.:/-]{1,120}",model):
            raise ValueError("Invalid local Ollama model name")
        self.model=model
    def encode(self,texts):
        result=[]
        # Disable proxy handling and redirects: only a direct local service may
        # receive private document content.
        class NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self,*args,**kwargs): return None
        opener=urllib.request.build_opener(urllib.request.ProxyHandler({}),NoRedirect())
        try:
            for pos in range(0,len(texts),16):
                batch=texts[pos:pos+16]
                req=urllib.request.Request("http://127.0.0.1:11434/api/embed",
                    json.dumps({"model":self.model,"input":batch,"truncate":False}).encode(),
                    {"Content-Type":"application/json"},method="POST")
                with opener.open(req,timeout=30) as resp:
                    data=json.loads(resp.read(8*1024*1024))
                values=data["embeddings"]
                if len(values)!=len(batch): raise ValueError("Unexpected embedding count")
                result.extend(values)
            arr=np.asarray(result,dtype=float)
            if arr.ndim!=2 or arr.shape[0]!=len(texts) or arr.shape[1]<1 or arr.shape[1]>8192 or not np.isfinite(arr).all():
                raise ValueError("Invalid embedding dimensions or values")
            if np.any(np.linalg.norm(arr,axis=1)==0): raise ValueError("Zero embedding")
            return normalize(arr)
        except (OSError,ValueError,KeyError,TypeError,urllib.error.URLError) as exc:
            raise RuntimeError("Configured local embedding service is unavailable or invalid") from exc
