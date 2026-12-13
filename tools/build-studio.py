import io, json, pathlib, subprocess, tempfile, wave, shutil, time
import imageio_ffmpeg
import requests
from PIL import Image, ImageOps
try:
    from piper import PiperVoice
except ImportError:
    from piper_tts import PiperVoice
from playwright.sync_api import sync_playwright

root = pathlib.Path(__file__).resolve().parents[1]
out = root / "studio-assets"
out.mkdir(exist_ok=True)
data = json.loads((root / "studio-data.json").read_text())
session = requests.Session()
session.headers["User-Agent"] = "MorningBriefing/1.0 (noncommercial educational media pilot; GitHub repository oxfrd1337/morning.briefing)"
manifest = {"voice": data["voice"], "media": {}, "scenes": [], "screenshots": {}, "errors": []}
def download(url, dest, max_bytes=150*1024*1024):
    with session.get(url, timeout=(15,60), stream=True) as resp:
        resp.raise_for_status()
        count = 0
        with open(dest, "wb") as file:
            for chunk in resp.iter_content(256*1024):
                count += len(chunk)
                if count > max_bytes: raise ValueError("file too large")
                file.write(chunk)
def run(*cmd):
    if cmd[0]=="ffmpeg": cmd=(shutil.which("ffmpeg") or imageio_ffmpeg.get_ffmpeg_exe(),*cmd[1:])
    p=subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=180)
    if p.returncode: raise RuntimeError(p.stderr.decode("utf-8","replace")[-800:])
with tempfile.TemporaryDirectory() as temp:
    temp=pathlib.Path(temp)
    for key, meta in data["media"].items():
        try:
            raw=temp/"download"
            try:
                download(meta["url"], raw, 50*1024*1024)
            except requests.HTTPError as error:
                if meta.get("alternateUrl"):
                    download(meta["alternateUrl"],raw,50*1024*1024)
                else:
                    raise
            finally:
                time.sleep(1.5)
            with Image.open(raw) as image:
                image=ImageOps.exif_transpose(image).convert("RGB")
                image.thumbnail((1920,1440), Image.Resampling.LANCZOS)
                target=out/(key+".jpg")
                image.save(target, quality=91, optimize=True)
                manifest["media"][key]={"file":str(target.relative_to(root)), "width":image.width,"height":image.height}
            print("IMAGE OK", key, flush=True)
        except Exception as e:
            manifest["errors"].append({"asset":key,"error":str(e)[:250]})
            print("IMAGE FAILED",key,str(e)[:160],flush=True)
    model=temp/"de_DE-kerstin-low.onnx"
    base="https://huggingface.co/rhasspy/piper-voices/resolve/v1.0.0/de/de_DE/kerstin/low/"
    download(base+model.name,model)
    download(base+model.name+".json",pathlib.Path(str(model)+".json"))
    voice=PiperVoice.load(str(model))
    for i,scene in enumerate(data["scenes"]):
        audio=out/f"speech-{i:02}.mp3"
        wav=temp/"speech.wav"
        with wave.open(str(wav),"wb") as f: voice.synthesize_wav(scene["say"],f)
        run("ffmpeg","-v","error","-y","-i",str(wav),"-codec:a","libmp3lame","-b:a","64k",str(audio))
        with wave.open(str(wav),"rb") as f: seconds=f.getnframes()/f.getframerate()
        if shutil.which("ffprobe"):
            seconds=float(subprocess.check_output(["ffprobe","-v","error","-show_entries","format=duration","-of","default=nw=1:nk=1",str(audio)],text=True).strip())
        rec={"audio":str(audio.relative_to(root)),"duration":round(seconds,3),"photos":[k for k in scene["photos"] if k in manifest["media"]]}
        if scene.get("video"):
            try:
                raw=temp/"video"
                download(scene["video"],raw,150*1024*1024)
                target=out/f"video-{i:02}.mp4"
                run("ffmpeg","-v","error","-y","-i",str(raw),"-t",str(min(30,seconds,scene.get("videoMax",30))),"-vf","scale=-2:720","-an","-c:v","libx264","-preset","fast","-crf","25","-pix_fmt","yuv420p","-movflags","+faststart",str(target))
                rec["video"]=str(target.relative_to(root))
                print("VIDEO OK",i,flush=True)
            except Exception as e:
                manifest["errors"].append({"asset":f"video-{i:02}","error":str(e)[:250]})
                print("VIDEO FAILED",i,str(e)[:160],flush=True)
        manifest["scenes"].append(rec)
        print("KERSTIN OK",i,round(seconds,2),flush=True)
    with sync_playwright() as p:
        browser=p.chromium.launch(headless=True)
        page=browser.new_page(viewport={"width":1440,"height":1000},device_scale_factor=1)
        for spec in data["screenshotSources"]:
            try:
                page.goto(spec["source"], wait_until="domcontentloaded",timeout=35000)
                heading=page.locator(spec["selector"]).filter(visible=True).first
                heading.wait_for(state="visible",timeout=10000)
                text=heading.inner_text()
                if not text.strip() or len(text)>400 or any(s in text.lower() for s in ["access denied","not found","just a moment","forbidden","captcha"]):
                    raise ValueError("heading not verified")
                dest=out/(spec["key"]+".png")
                heading.screenshot(path=str(dest),animations="disabled",timeout=10000)
                manifest["screenshots"][spec["key"]]={"file":str(dest.relative_to(root)),"title":text.strip(),"credit":spec["credit"],"license":spec["license"],"source":spec["source"],"scenes":spec["scenes"]}
                print("SCREENSHOT OK",spec["key"],text[:100],flush=True)
            except Exception as e:
                manifest["errors"].append({"asset":spec["key"],"error":str(e)[:250]})
                print("SCREENSHOT FAILED",spec["key"],str(e)[:150],flush=True)
        browser.close()
    assert len(manifest["scenes"])==len(data["scenes"])
    assert all(x["duration"]>0 for x in manifest["scenes"])
    assert all(x["photos"] for x in manifest["scenes"]), "At least one real photo per scene required"
    manifest["duration"]=round(sum(x["duration"] for x in manifest["scenes"]),3)
    (out/"manifest.json").write_text(json.dumps(manifest,ensure_ascii=False,indent=2))
    print("REPORT",json.dumps({"voice":manifest["voice"],"duration":manifest["duration"],"images":len(manifest["media"]),"videos":sum("video" in x for x in manifest["scenes"]),"screenshots":len(manifest["screenshots"]),"errors":manifest["errors"]},ensure_ascii=False),flush=True)
