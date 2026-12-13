import json, pathlib, tempfile, subprocess, wave, re, hashlib, shutil
import requests, imageio_ffmpeg
from piper import PiperVoice
from playwright.sync_api import sync_playwright
root=pathlib.Path(__file__).resolve().parents[1]
out=root/"source-assets"
out.mkdir(exist_ok=True)
data=json.loads((root/"source-edition-data.json").read_text())
old=json.loads((root/"studio-assets/manifest.json").read_text())
assert len(old["scenes"])==len(data["scenes"])
manifest={"voice":data["voice"],"scenes":[],"sources":{},"media":old["media"],"errors":[]}
def path(p):return str(p.relative_to(root))
def run(*cmd):
    subprocess.run(cmd,check=True,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE,timeout=180)
with tempfile.TemporaryDirectory() as td:
    temp=pathlib.Path(td)
    model=temp/"de_DE-thorsten-high.onnx"
    base="https://huggingface.co/rhasspy/piper-voices/resolve/v1.0.0/de/de_DE/thorsten/high/"
    for f in [model,pathlib.Path(str(model)+".json")]:
        with requests.get(base+f.name,stream=True,timeout=(20,120)) as res:
            res.raise_for_status()
            with f.open("wb") as file:
                for chunk in res.iter_content(256*1024):file.write(chunk)
    voice=PiperVoice.load(str(model))
    ffmpeg=shutil.which("ffmpeg") or imageio_ffmpeg.get_ffmpeg_exe()
    for i,s in enumerate(data["scenes"]):
        marks=[]; frames=[]; params=None; pos=0
        for segment in s["segments"]:
            part=temp/"part.wav"
            with wave.open(str(part),"wb") as f:voice.synthesize_wav(segment,f)
            with wave.open(str(part),"rb") as f:
                p=f.getparams()
                if params is None:params=p
                assert (p.nchannels,p.sampwidth,p.framerate)==(params.nchannels,params.sampwidth,params.framerate)
                audio=f.readframes(f.getnframes())
                duration=f.getnframes()/f.getframerate()
            marks.append({"at":round(pos,3),"end":round(pos+duration,3),"text":segment})
            frames.append(audio)
            frames.append(b"\0"*int(params.framerate*.09)*params.nchannels*params.sampwidth)
            pos+=duration+int(params.framerate*.09)/params.framerate
        wav=temp/"speech.wav"
        with wave.open(str(wav),"wb") as f:
            f.setparams(params)
            f.writeframes(b"".join(frames))
        audio=out/f"thorsten-{i:02}.mp3"
        run(ffmpeg,"-v","error","-y","-i",str(wav),"-codec:a","libmp3lame","-b:a","96k",str(audio))
        rec={"audio":path(audio),"duration":round(pos,3),"marks":marks,"photos":[k for k in s["editorialPhotos"] if k in old["media"]]}
        if s.get("video") and old["scenes"][i].get("video"):rec["video"]=old["scenes"][i]["video"]
        manifest["scenes"].append(rec)
        print("THORSTEN OK",i,len(marks),round(pos,2),flush=True)
def fail(title):return not title.strip() or len(title.split())>25 or any(x in title.lower() for x in ["access denied","not found","just a moment","forbidden","captcha","seite nicht gefunden","enable javascript","403 forbidden","404 error","request blocked","something went wrong","verify you are human","error occurred"])
# Record real visible, short source headlines only. No full article copies, no paywall circumvention.
with sync_playwright() as p:
    browser=p.chromium.launch(headless=True)
    for i,s in enumerate(data["scenes"]):
        url=s["source"]
        if url in manifest["sources"]:continue
        key=hashlib.sha256(url.encode()).hexdigest()[:12]
        page=browser.new_page(viewport={"width":1440,"height":1000},device_scale_factor=1)
        try:
            response=page.goto(url,wait_until="domcontentloaded",timeout=22000)
            if response and response.status>=400:raise ValueError("HTTP "+str(response.status))
            heading=page.locator("main h1, article h1, h1").filter(visible=True).first
            heading.wait_for(state="visible",timeout=6000)
            title=heading.inner_text().strip()
            if fail(title):raise ValueError("no suitable short original headline")
            dest=out/(key+".png")
            heading.screenshot(path=str(dest),animations="disabled",timeout=7000)
            manifest["sources"][url]={"file":path(dest),"title":title,"url":url,"kind":"Original-Webseitenüberschrift (Ausschnitt)"}
            print("SOURCE OK",i,title[:100],flush=True)
        except Exception as e:
            manifest["sources"][url]={"url":url,"kind":"Quellenlink (kein Screenshot)"}
            manifest["errors"].append({"source":url,"error":str(e)[:180]})
            print("SOURCE UNAVAILABLE",i,str(e)[:120],flush=True)
        finally:page.close()
    browser.close()
# Preserve the old, verified headline captures when a later request was blocked.
for shot in old.get("screenshots",{}).values():
    url=shot["source"]
    if not manifest["sources"].get(url,{}).get("file"):
        manifest["sources"][url]={"file":shot["file"],"title":shot["title"],"url":url,"kind":"Original-Webseitenüberschrift (vorheriger Abruf)"}
manifest["duration"]=round(sum(x["duration"] for x in manifest["scenes"]),3)
assert all(x["duration"]>0 and x["marks"] for x in manifest["scenes"])
(out/"manifest.json").write_text(json.dumps(manifest,ensure_ascii=False,indent=2))
print("REPORT",json.dumps({"voice":manifest["voice"],"duration":manifest["duration"],"audio":len(manifest["scenes"]),"segments":sum(len(x["marks"]) for x in manifest["scenes"]),"screenshots":sum(bool(x.get("file")) for x in manifest["sources"].values()),"sources":len(manifest["sources"]),"errors":manifest["errors"]},ensure_ascii=False),flush=True)
