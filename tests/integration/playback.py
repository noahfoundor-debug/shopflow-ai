import base64
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
import subprocess
from threading import Event, Thread


def verify(target):
    done = Event()
    page = b"""<!doctype html><video muted src="data:video/mp4;base64,""" + base64.b64encode(target.read_bytes()) + b""""></video>
    <script>
    const v = document.querySelector('video');
    async function check(){
      await v.play();
      const tick = () => new Promise(resolve => v.requestVideoFrameCallback(resolve));
      while(v.currentTime < .35) await tick();
      const before = v.currentTime;
      v.pause();
      const seek = new Promise(resolve => v.onseeked = resolve);
      v.currentTime = 3;
      await seek;
      const after = v.currentTime;
      await v.play();
      while(v.currentTime < 3.4) await tick();
      if(before < 1.5 && Math.abs(after-3)<.05 && v.duration===5 && v.videoWidth===360)
        await fetch('/pass/'+[before,after,v.currentTime].join('/'));
    }
    check();
    </script>"""

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            if self.path == "/":
                self.wfile.write(page)
            elif self.path.startswith("/pass/"):
                done.set()

    chrome = os.getenv("CHROME", r"C:\Program Files\Google\Chrome\Application\chrome.exe")
    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        Thread(target=server.serve_forever, daemon=True).start()
        with subprocess.Popen([chrome, "--headless", "--no-first-run", "--disable-background-networking",
                               "--disable-sync", "--user-data-dir=" + str(target.parent/"profile"),
                               f"http://127.0.0.1:{server.server_port}/"]) as proc:
            try:
                if not done.wait(20):
                    raise RuntimeError("playback/seek timed out")
                print("PASS native Chrome play, seek, resume")
            finally:
                proc.terminate()
                server.shutdown()
