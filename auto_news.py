import os
import json
import glob
import time
import hashlib
import textwrap
import subprocess

import feedparser
import requests

from gtts import gTTS
from PIL import Image, ImageDraw, ImageFont

# ============ সেটিংস ============
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")
FB_PAGE_ID = os.getenv("FB_PAGE_ID")
FB_PAGE_TOKEN = os.getenv("FB_PAGE_TOKEN")

PAGE_NAME = "আপনার পেজের নাম"

FEEDS = {
    "প্রথম আলো": "https://www.prothomalo.com/feed",
    "ডেইলি স্টার": "https://www.thedailystar.net/frontpage/rss.xml",
    "বাংলা ট্রিবিউন": "https://www.banglatribune.com/feed",
    "যুগান্তর": "https://www.jugantor.com/feed/rss.xml",
}

MAX_POSTS_PER_RUN = 2
OUTPUT_DIR = "output"
SEEN_FILE = "seen.txt"
API = "https://graph.facebook.com/v19.0"




def find_font():
    paths = glob.glob("/usr/share/fonts/**/NotoSansBengali*.ttf", recursive=True)
    bold = [p for p in paths if "Bold" in p]
    if bold:
        return bold[0]
    if paths:
        return paths[0]
    raise RuntimeError("বাংলা ফন্ট পাওয়া যায়নি")


FONT_PATH = find_font()


# ============ আগে পোস্ট হওয়া খবরের তালিকা ============
def load_seen():
    if not os.path.exists(SEEN_FILE):
        return set()
    with open(SEEN_FILE, encoding="utf-8") as f:
        return set(
            line.strip() for line in f
            if line.strip() and not line.startswith("#")
        )


def save_seen(link):
    with open(SEEN_FILE, "a", encoding="utf-8") as f:
        f.write(link + "\n")


# ============ খবর সংগ্রহ ============
def collect_news(seen):
    items = []
    for source, url in FEEDS.items():
        try:
            feed = feedparser.parse(url)
        except Exception as e:
            print("ফিড সমস্যা:", source, e)
            continue
        for entry in feed.entries[:5]:
            link = entry.get("link")
            title = entry.get("title")
            if not link or not title or link in seen:
                continue
            items.append({"source": source, "title": title, "link": link})
    return items


# ============ এআই সারাংশ ============
PROMPT = """তুমি একজন বাংলা নিউজ পেজের সম্পাদক।
নিচের শিরোনাম থেকে নিজের ভাষায় নতুন করে লেখো।
মূল বাক্য হুবহু কপি করবে না।
শুধু JSON দাও, এই চারটা key সহ:
headline: সর্বোচ্চ ৮ শব্দের আকর্ষণীয় শিরোনাম
summary: ২-৩ লাইনের সারাংশ
reel_script: ২৫ সেকেন্ডে পড়া যায় এমন ছোট ভয়েসওভার
hashtags: ৩টা হ্যাশট্যাগের তালিকা

মূল শিরোনাম: {title}
সূত্র: {source}
"""


def summarize(item):
    url = (
        "https://generativelanguage.googleapis.com/v1beta/models/"
        ""gemini-flash-latest:generateContent""
    )
    body = {
        "contents": [{
            "parts": [{
                "text": PROMPT.format(
                    title=item["title"], source=item["source"]
                )
            }]
        }],
        "generationConfig": {"responseMimeType": "application/json"},
    }
    r = requests.post(
        url,
        headers={"x-goog-api-key": GEMINI_API_KEY},
        json=body,
        timeout=60,
    )
    r.raise_for_status()
    text = r.json()["candidates"][0]["content"]["parts"][0]["text"]
    text = text.replace("```json", "").replace("```", "").strip()
    return json.loads(text)


# ============ থাম্বনেল ============
def make_thumbnail(headline, source, name):
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    W, H = 1080, 1080
    img = Image.new("RGB", (W, H), (15, 23, 42))
    d = ImageDraw.Draw(img)
    d.rectangle([0, 0, W, 40], fill=(220, 38, 38))

    font = ImageFont.truetype(FONT_PATH, 78)
    small = ImageFont.truetype(FONT_PATH, 40)

    y = 220
    for line in textwrap.wrap(headline, width=16):
        d.text((70, y), line, font=font, fill=(255, 255, 255))
        y += 110

    d.text((70, H - 140), "সূত্র: " + source, font=small, fill=(250, 204, 21))
    d.text((70, H - 80), PAGE_NAME, font=small, fill=(148, 163, 184))

    path = os.path.join(OUTPUT_DIR, name + ".jpg")
    img.save(path, quality=92)
    return path


# ============ রিলস ============
def make_reel(image_path, script, name):
    audio_path = os.path.join(OUTPUT_DIR, name + ".mp3")
    video_path = os.path.join(OUTPUT_DIR, name + ".mp4")

    gTTS(text=script, lang="bn").save(audio_path)

    cmd = [
        "ffmpeg", "-y",
        "-loop", "1", "-i", image_path,
        "-i", audio_path,
        "-c:v", "libx264", "-tune", "stillimage",
        "-c:a", "aac", "-b:a", "192k",
        "-vf", "scale=1080:1920:force_original_aspect_ratio=decrease,"
               "pad=1080:1920:(ow-iw)/2:(oh-ih)/2:color=0x0f172a",
        "-pix_fmt", "yuv420p",
        "-shortest", video_path,
    ]
    subprocess.run(cmd, check=True)
    return video_path


# ============ ফেসবুক ============
def post_photo(image_path, caption):
    url = f"{API}/{FB_PAGE_ID}/photos"
    with open(image_path, "rb") as f:
        r = requests.post(
            url,
            data={"caption": caption, "access_token": FB_PAGE_TOKEN},
            files={"source": f},
            timeout=120,
        )
    print("ছবি পোস্ট:", r.status_code, r.text)
    return r.ok


def post_reel(video_path, caption):
    start = requests.post(
        f"{API}/{FB_PAGE_ID}/video_reels",
        data={"upload_phase": "start", "access_token": FB_PAGE_TOKEN},
        timeout=60,
    ).json()
    video_id = start.get("video_id")
    upload_url = start.get("upload_url")
    if not video_id or not upload_url:
        print("রিল শুরু হয়নি:", start)
        return False

    file_size = os.path.getsize(video_path)
    with open(video_path, "rb") as f:
        up = requests.post(
            upload_url,
            headers={
                "Authorization": "OAuth " + FB_PAGE_TOKEN,
                "offset": "0",
                "file_size": str(file_size),
            },
            data=f,
            timeout=600,
        )
    print("রিল আপলোড:", up.status_code, up.text)

    fin = requests.post(
        f"{API}/{FB_PAGE_ID}/video_reels",
        data={
            "upload_phase": "finish",
            "video_id": video_id,
            "video_state": "PUBLISHED",
            "description": caption,
            "access_token": FB_PAGE_TOKEN,
        },
        timeout=60,
    )
    print("রিল পোস্ট:", fin.status_code, fin.text)
    return fin.ok


# ============ মূল কাজ ============
def run_once():
    print("নতুন খবর খোঁজা হচ্ছে...")
    seen = load_seen()
    items = collect_news(seen)[:MAX_POSTS_PER_RUN]

    if not items:
        print("নতুন খবর নেই")
        return

    for item in items:
        try:
            data = summarize(item)
            name = hashlib.md5(item["link"].encode()).hexdigest()[:10]

            image = make_thumbnail(data["headline"], item["source"], name)

            caption = (
                data["headline"] + "\n\n"
                + data["summary"] + "\n\n"
                + "সূত্র: " + item["source"] + "\n"
                + item["link"] + "\n\n"
                + " ".join(data["hashtags"])
            )

            ok = post_photo(image, caption)
            if ok:
                save_seen(item["link"])

            video = make_reel(image, data["reel_script"], name)
            post_reel(video, data["headline"] + "\n\nসূত্র: " + item["source"])

            time.sleep(20)
        except Exception as e:
            print("সমস্যা হয়েছে:", e)


if __name__ == "__main__":
    run_once()
