"""Run the actual dashboard through a browser and the HTTP server."""
import os, socket, subprocess, sys, tempfile, time, urllib.request
from pathlib import Path
from playwright.sync_api import sync_playwright, expect

def run():
    with tempfile.TemporaryDirectory() as tmp:
        with socket.socket() as s:
            s.bind(("127.0.0.1",0));port=s.getsockname()[1]
        base=f"http://127.0.0.1:{port}"
        env=dict(os.environ,RAG_DB_PATH=str(Path(tmp)/"browser.db"),OPENBLAS_NUM_THREADS="1",OMP_NUM_THREADS="1")
        env.pop("RAG_EMBEDDING_MODEL",None)
        proc=subprocess.Popen([sys.executable,"-m","uvicorn","rag_copilot.app:app","--host","127.0.0.1","--port",str(port)],env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        try:
            for _ in range(100):
                try: urllib.request.urlopen(base+"/health",timeout=1).close();break
                except OSError: time.sleep(.1)
            else: raise RuntimeError("Server failed startup")
            with sync_playwright() as pw:
                executable=os.environ.get("CHROMIUM_PATH")
                if not executable and not Path(pw.chromium.executable_path).exists() and Path("/usr/bin/chromium").exists():executable="/usr/bin/chromium"
                browser=pw.chromium.launch(headless=True,executable_path=executable)
                errors=[]
                page=browser.new_page(viewport={"width":1100,"height":850})
                page.on("pageerror",lambda error:errors.append(str(error)))
                page.goto(base)
                expect(page.locator("#health")).to_contain_text("healthy")
                page.fill("#email","browser@example.test");page.fill("#password","secure-test-password")
                page.click("#register");expect(page.locator("#status")).to_contain_text("Account created")
                page.click("#auth-form button[type=submit]");expect(page.locator("#workspace")).to_be_visible()
                page.locator("#file").set_input_files({"name":"policy.txt","mimeType":"text/plain","buffer":b"Atlas warranty coverage expires after 45 days."})
                page.click("#upload button");expect(page.locator("#docs")).to_contain_text("policy.txt")
                page.fill("#question","What is Atlas warranty coverage?")
                page.check("#review");page.click("#query button")
                expect(page.locator("#result")).to_contain_text("45 days")
                expect(page.locator("#result")).to_contain_text("SHA-256")
                expect(page.locator("#reviews")).to_contain_text("pending")
                page.get_by_label("Decision rationale").fill("Verified source.")
                page.locator("#reviews").get_by_role("button",name="approved").click()
                expect(page.locator("#reviews")).to_contain_text("approved")
                page.set_viewport_size({"width":390,"height":844})
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"),"mobile overflow"
                page.click("#logout");expect(page.locator("#auth")).to_be_visible()
                assert not errors,errors
                browser.close()
            print("Browser smoke passed: live HTTP auth, ingest, grounded query, citations, review, mobile width, logout; no JS page errors.")
        finally:
            proc.terminate();proc.wait(timeout=10)

if __name__=="__main__":run()
