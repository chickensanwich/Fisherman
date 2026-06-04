<<<<<<< Updated upstream
from fastapi import FastAPI, HTTPException, Header, Depends
=======
from doctest import Example
from fastapi import FastAPI, HTTPException, Header
>>>>>>> Stashed changes
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from pydantic import BaseModel
from neo4j import GraphDatabase
from deep_translator import GoogleTranslator
import requests
import langdetect
import os
import sys
import json
import re
import uuid
import hashlib
import subprocess
import threading
from datetime import datetime, timezone
from pathlib import Path
from dotenv import load_dotenv
import asyncio
from fastapi import File, UploadFile
from google.cloud import speech as gcp_speech
load_dotenv()

app = FastAPI(title="FisherMen Chatbot API")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

BASE_DIR = Path(__file__).parent
app.mount("/css", StaticFiles(directory=BASE_DIR / "css"), name="css")
app.mount("/js", StaticFiles(directory=BASE_DIR / "js"), name="js")
app.mount("/assets", StaticFiles(directory=BASE_DIR / "assets"), name="assets")
if (BASE_DIR / "tts_audio").exists():
    app.mount("/tts_audio", StaticFiles(directory=BASE_DIR / "tts_audio"), name="tts_audio")

@app.get("/")
async def serve_index():
    return FileResponse(BASE_DIR / "index.html")

@app.get("/settings-page")
async def serve_settings_page():
    return FileResponse(BASE_DIR / "settings.html")

@app.get("/admin-page")
async def serve_admin_page():
    return FileResponse(BASE_DIR / "admin.html")

# ====================== CONFIG ======================
OLLAMA_URL    = "http://localhost:11434/api/chat"
MODEL_NAME    = "gemma3:1b"
SYSTEM_PROMPT = (
    "You are an expert fishing assistant. You must answer the user's question using ONLY the provided [DATABASE FACTS].\n\n"
    
    "EXAMPLE 1 (Baits & Gear):\n"
    "[DATABASE FACTS]\n"
    "- Fact: Bait 'Dough Bait' attracts FishSpecies 'Catla'.\n"
    "User: কাতলা মাছ কোন খাবার দিয়ে ধরা যায়? (What food catches Katala?)\n"
    "Assistant: কাতলা (Catla) মাছ ধরতে Dough Bait বা আটার টোপ ব্যবহার করা যায়।\n\n"
    
    "EXAMPLE 2 (Bans & Prohibitions):\n"
    "[DATABASE FACTS]\n"
    "- Fact: Activity 'River Fishing' is banned in Month 'September'.\n"
    "User: সেপ্টেম্বর মাসে মাছ ধরা কি নিষিদ্ধ? (Is fishing prohibited in September?)\n"
    "Assistant: হ্যাঁ, সেপ্টেম্বর মাসে নদীতে মাছ ধরা (River Fishing) নিষিদ্ধ।\n\n"
    
    "HOW TO READ THE DATABASE FACTS (CHEAT SHEET):\n"
    "- 'Bait X attracts Fish Y' -> X is the bait/food used to catch Y.\n"
    "- 'Gear X is suitable for Fish Y' -> X is the rod, net, or tool used to catch Y.\n"
    "- 'Fish X is found in WaterBody Y' -> Y is the river or location to catch X.\n"
    "- 'Fish X is best in Month Y' -> Y is the best time to catch X.\n"
    "- 'is banned in' or 'protected in' -> Fishing is prohibited, illegal, restricted, or not allowed.\n\n"
    
    "CRITICAL CONSTRAINTS:\n"
    "- BE DIRECT: Answer immediately. List all relevant items found in the facts.\n"
    "- SYNONYMS: 'Banned', 'Prohibited', and 'Not allowed' all mean the exact same thing. Treat them interchangeably.\n"
    "- NO FILLER: Never say 'According to the database' or 'The facts show'.\n"
    "- MISSING INFO: If the provided facts do not contain the answer to the user's specific question, you must output exactly: 'I do not have that information right now.'\n"
)
NEO4J_URI      = "bolt://localhost:7687"
NEO4J_USER     = "neo4j"
NEO4J_PASSWORD = os.getenv("NEO4J_PASSWORD", "nej4nej4")

# ====================== GOOGLE CLOUD SPEECH-TO-TEXT ======================
speech_client = None

def _get_speech_client():
    global speech_client
    if speech_client is None:
        speech_client = gcp_speech.SpeechClient()
    return speech_client

# ====================== JSON FILE STORAGE ======================
USERS_FILE     = Path("users.json")
FEEDBACKS_FILE = Path("feedbacks.json")
CHATS_FILE     = Path("chats.json")
SETTINGS_FILE  = Path("settings.json")

_DEFAULTS = {
    "neo4j_mode":          "local",
    "neo4j_uri":           NEO4J_URI,
    "neo4j_user":          NEO4J_USER,
    "neo4j_password":      NEO4J_PASSWORD,
    "neo4j_cloud_uri":     "",
    "neo4j_cloud_user":    "",
    "neo4j_cloud_password": "",
    "tunnel_hostname":      "",
    "tunnel_token":        "",
    "ollama_url":          OLLAMA_URL,
    "model_name":          MODEL_NAME,
    "google_creds_path":   os.getenv("GOOGLE_APPLICATION_CREDENTIALS", ""),
    "system_prompt":       SYSTEM_PROMPT,
}


def _load_settings() -> dict:
    if not SETTINGS_FILE.exists():
        return dict(_DEFAULTS)
    stored = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
    return {**_DEFAULTS, **stored}


def _save_settings_file(data: dict) -> None:
    SETTINGS_FILE.write_text(json.dumps(data, indent=2), encoding="utf-8")


def _apply_settings(s: dict) -> None:
    global neo4j_driver, OLLAMA_URL, MODEL_NAME, SYSTEM_PROMPT
    OLLAMA_URL    = s["ollama_url"]
    MODEL_NAME    = s["model_name"]
    SYSTEM_PROMPT = s.get("system_prompt") or SYSTEM_PROMPT
    if s.get("google_creds_path"):
        os.environ["GOOGLE_APPLICATION_CREDENTIALS"] = s["google_creds_path"]
    if s.get("neo4j_mode") == "cloud":
        uri      = s.get("neo4j_cloud_uri", "")
        user     = s.get("neo4j_cloud_user", "")
        password = s.get("neo4j_cloud_password", "")
    else:
        uri      = s["neo4j_uri"]
        user     = s["neo4j_user"]
        password = s["neo4j_password"]
    try:
        neo4j_driver.close()
    except Exception:
        pass
    neo4j_driver = GraphDatabase.driver(uri, auth=(user, password))


# Boot: apply persisted settings (if any) over the compiled defaults
_apply_settings(_load_settings())

# ====================== ADMIN AUTH ======================
ADMIN_CONFIG_FILE = Path("admin_config.json")

def _load_admin_password() -> str:
    if not ADMIN_CONFIG_FILE.exists():
        return "admin"
    try:
        config = json.loads(ADMIN_CONFIG_FILE.read_text(encoding="utf-8"))
        return config.get("admin_password", "admin")
    except Exception:
        return "admin"

async def require_admin(x_admin_password: str = Header(...)) -> None:
    if x_admin_password != _load_admin_password():
        raise HTTPException(status_code=401, detail="Invalid admin password.")

# ====================== DATABASES ======================
# neo4j_driver is initialised inside _apply_settings above


def _load_users() -> list:
    if not USERS_FILE.exists():
        return []
    return json.loads(USERS_FILE.read_text(encoding="utf-8"))


def _save_users(users: list) -> None:
    USERS_FILE.write_text(json.dumps(users, indent=2), encoding="utf-8")


def _load_feedbacks() -> list:
    if not FEEDBACKS_FILE.exists():
        return []
    return json.loads(FEEDBACKS_FILE.read_text(encoding="utf-8"))


def _save_feedbacks(feedbacks: list) -> None:
    FEEDBACKS_FILE.write_text(json.dumps(feedbacks, indent=2), encoding="utf-8")


def _load_chats() -> list:
    if not CHATS_FILE.exists():
        return []
    return json.loads(CHATS_FILE.read_text(encoding="utf-8"))


def _save_chats(chats: list) -> None:
    CHATS_FILE.write_text(json.dumps(chats, indent=2), encoding="utf-8")


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _hash_password(password: str) -> str:
    return hashlib.sha256(password.encode()).hexdigest()


def _validate_identifier(name: str) -> str:
    if not re.match(r'^[A-Za-z_][A-Za-z0-9_]*$', name):
        raise HTTPException(status_code=400, detail=f"Invalid identifier '{name}': use letters, digits, underscores only.")
    return name


def _get_element_id(entity) -> str:
    if hasattr(entity, 'element_id'):
        return entity.element_id
    return str(entity.id)


# ====================== AUTH DEPENDENCY ======================
async def require_approved_user(x_fisherman_id: str = Header(...)) -> str:
    users = _load_users()
    user  = next((u for u in users if u["fishermanId"] == x_fisherman_id), None)
    if not user:
        raise HTTPException(status_code=401, detail="Unknown Fisherman ID.")
    if user["status"] == "pending":
        raise HTTPException(status_code=403, detail="Account pending admin approval.")
    if user["status"] == "rejected":
        raise HTTPException(status_code=403, detail="Account rejected. Contact support.")
    return x_fisherman_id


# ====================== MODELS ======================
class ChatRequest(BaseModel):
    message: str
    chat_id: str

class SignupRequest(BaseModel):
    name: str
    fishermanId: str
    country: str
    location: str
    password: str

class LoginRequest(BaseModel):
    fishermanId: str
    password: str

class FeedbackRequest(BaseModel):
    type: str
    reason: str = ""
    comments: str = ""
    message: str = ""
    userQuestion: str = ""

class TitleUpdate(BaseModel):
    title: str

class PinUpdate(BaseModel):
    pinned: bool

class CreateNodeRequest(BaseModel):
    label: str
    properties: dict = {}

class UpdateNodeRequest(BaseModel):
    node_id: str
    properties: dict

class CreateRelationshipRequest(BaseModel):
    from_id: str
    to_id: str
    rel_type: str
    properties: dict = {}


# ====================== LANGUAGE & KNOWLEDGE GRAPH ======================
def detect_language(text: str) -> str:
    if not text or not text.strip():
        return "en"
    try:
        return langdetect.detect(text.strip())
    except Exception:
        return "en"


def translate(text: str, source: str, target: str) -> str:
    try:
        return GoogleTranslator(source=source, target=target).translate(text)
    except Exception as e:
        print(f"[TRANSLATION ERROR] {e}")
        return text


def extract_database_keywords_via_llm(user_message: str) -> list:
    try:

        prompt = f"""Extract the main entities (fish, bait, location, gear, weather, water condition, month, season, constraints) from the text.
        
Example 1:
Text: নদীর পানি ঘোলা থাকলে কি জাল দিয়ে মাছ ধরা যাবে? (If river water is murky, can I catch fish with a net?)
Keywords: Murky Water, Net, Catch

Example 2:
Text: অক্টোবর মাসে ইলিশ মাছ ধরা কি ঠিক হবে? (Is it okay to catch Hilsa fish in October?)
Keywords: October, Hilsa

Example 3:
Text: কাতলা মাছ কোন টোপ দিয়ে ধরা যায়? (Which bait catches Katala fish?)
Keywords: Katala, Bait

Text: {user_message}
Keywords:"""

        response = requests.post(OLLAMA_URL, json={
            "model": MODEL_NAME,
            "messages": [{"role": "user", "content": prompt}],
            "stream": False,
            "options": {"temperature": 0.2}
        }, timeout=10)
        
        response.raise_for_status()
        data = response.json()
        
        content = ""
        if "message" in data and "content" in data["message"]:
            content = data["message"]["content"].strip()
        elif "response" in data:
            content = data["response"].strip()
            
        
        if '</think>' in content:
            content = content.split('</think>')[-1]
        content = content.replace('<think>', '')
        
        content = content.replace('\n', ',') 
        raw_keywords = [
            kw.strip() for kw in content.split(',') 
            if kw.strip() and '<' not in kw and '>' not in kw
        ]
        
        if len(raw_keywords) == 1 and ' ' in raw_keywords[0]:
            raw_keywords = raw_keywords[0].split(' ')
            
        
        alias_map = {
            # === FISH SPECIES ===
            "katala": "Catla", "katla": "Catla",
            "rui": "Rohu", "rohu": "Rohu",
            "bhetki": "Vetki", "barramundi": "Vetki",
            "ilish": "Hilsa", "hilsha": "Hilsa",
            "shrimp": "Chingri", "prawn": "Chingri", "lobster": "Chingri",
            "magur": "Magur", "catfish": "Magur",
            "boal": "Boal", "wallago": "Boal",
            "pabda": "Pabda",
            "koi": "Koi", "climbing perch": "Koi",
            "pangas": "Pangas", "pangasius": "Pangas",
            "mrigal": "Mrigal", "mirgal": "Mrigal",
            "tilapia": "Tilapia",
            "tengra": "Tengra",
            "chital": "Chital", "knifefish": "Chital",
            "shol": "Shoal", "shoal": "Shoal", "snakehead": "Shoal",
            "taki": "Taki",
            "puti": "Puti", "punti": "Puti",
            "mola": "Mola",
            "kachki": "Kachki",
            "ayre": "Ayre", "aor": "Ayre",
            "baam": "Baam", "eel": "Baam",
            "rupchanda": "Rupchanda", "pomfret": "Rupchanda",

            # === BAIT & FOOD ===
            "earthworm": "Worm", "worm": "Worm", "kecho": "Worm",
            "dough": "Dough Bait", "ata": "Dough Bait", "bread": "Dough Bait", "paste": "Dough Bait",
            "ant eggs": "Ant Eggs", "piprar dim": "Ant Eggs",
            "snail": "Snail", "shamuk": "Snail",
            "crab": "Small Crab", "kakra": "Small Crab",
            "insects": "Insects", "poka": "Insects",
            "frog": "Frog", "bang": "Frog",
            "minnow": "Minnow", "small fish": "Minnow",
            "char": "Groundbait",

            # === GEAR & TECHNIQUES ===
            "hook": "Hook and Line", "borshi": "Hook and Line",
            "rod": "Float Rod", "chhip": "Float Rod",
            "net": "Fishing Net", "jal": "Fishing Net",
            "cast net": "Cast Net", "jhaki jal": "Cast Net",
            "push net": "Push Net", "thela jal": "Push Net",
            "gill net": "Gill Net", "current jal": "Gill Net",
            "trap": "Trap Basket", "chhai": "Trap Basket", "antol": "Trap Basket",
            "long line": "Long Line",
            "bottom rig": "Bottom Rig",
            "night fishing": "Night Fishing",
            "netting": "Net Setting",
            "boat fishing": "Boat Fishing",

            # === WATER & WEATHER CONDITIONS ===
            "murky": "Murky Water", "ghola": "Murky Water", "muddy": "Murky Water",
            "current": "Fast Current", "srot": "Fast Current",
            "rough": "Rough Water",
            "stormy": "Stormy", "jhor": "Stormy",
            "rainy": "Rainy", "brishti": "Rainy",
            "windy": "Windy",
            "foggy": "Foggy", "kuasha": "Foggy",
            "high tide": "High Tide", "joar": "High Tide",
            "low tide": "Low Tide", "vata": "Low Tide",
            "monsoon": "Monsoon", "borsha": "Monsoon",
            "sea": "Sea Fishing", "ocean": "Sea Fishing"
        }
        
        final_keywords = []
        for kw in raw_keywords:
            kw_clean = kw.strip()
         
            if len(kw_clean) > 2:
                kw_lower = kw_clean.lower()
                
               
                if kw_lower in alias_map:
                    final_keywords.append(alias_map[kw_lower])
                  
                    final_keywords.append(kw_clean) 
                else:
                    final_keywords.append(kw_clean)
                    
        return final_keywords
            
    except Exception as e:
        print(f"[LLM KEYWORD EXTRACTION FAILED]: {e}")
        
    return []
    
def query_knowledge_graph(english_message: str) -> str:
    raw_keywords = extract_database_keywords_via_llm(english_message)
    
    stop_words = {"food", "bait", "fish", "fishing", "catch", "river", "water", "gear", "net", "how", "what", "where", "best", "the", "a", "an"}
    keywords = [kw for kw in raw_keywords if kw.lower() not in stop_words]
    
    print(f"DEBUG UNIVERSAL LLM KEYWORDS SEARCHING FOR: {keywords}")
    
    if not keywords:
        return ""
        
    context_parts = set() 

    with neo4j_driver.session() as session:
        
        result = session.run(
            """
            MATCH (n)
            WHERE any(kw IN $keywords WHERE toLower(n.name) CONTAINS toLower(kw))
            
            OPTIONAL MATCH (n)-[r]-(m)
            RETURN 
                n, r,
                labels(startNode(r))[0] AS start_label, startNode(r).name AS start_name,
                type(r) AS r_type,
                labels(endNode(r))[0] AS end_label, endNode(r).name AS end_name
            LIMIT 15
            """,
            keywords=keywords
        )
        
        for record in result:
            r_type = record["r_type"]
            node = record["n"]
            
            if r_type:
                start_label = record["start_label"] or "Entity"
                start_name = record["start_name"] or "Unknown"
                end_label = record["end_label"] or "Entity"
                end_name = record["end_name"] or "Unknown"
                
                clean_rel = r_type.lower().replace("_", " ")
                
                fact = f"- Fact: {start_label} '{start_name}' {clean_rel} {end_label} '{end_name}'."
                context_parts.add(fact)
            else:
                n_label = list(node.labels)[0] if node.labels else "Entity"
                n_name = node.get("name", "Unknown")
                context_parts.add(f"- Fact: {n_label} '{n_name}' exists in the database.")

    context_list = list(context_parts)
    return "Relevant knowledge graph context:\n" + "\n".join(context_list) if context_list else ""

# ====================== AUTO-GENERATE CHAT TITLE ======================
async def generate_chat_title(user_message: str, bot_reply: str) -> str:
    try:
        prompt = f"""এই চ্যাটের জন্য একটি সংক্ষিপ্ত, স্পষ্ট এবং উপযুক্ত শিরোনাম (সর্বোচ্চ ৬ শব্দ) বাংলায় তৈরি করো।
প্রসঙ্গ (Context):
ব্যবহারকারীর প্রথম মেসেজ: {user_message}
সহকারীর উত্তর: {bot_reply[:300]}

শিরোনাম (শুধুমাত্র শিরোনামটি ফেরত দাও, কোনো ব্যাখ্যা বা কোটেশন চিহ্ন দেবে না):"""

        response = requests.post(OLLAMA_URL, json={
            "model": MODEL_NAME,
            "messages": [{"role": "user", "content": prompt}],
            "stream": False
        }, timeout=12)
        response.raise_for_status()
        data  = response.json()
        title = ""
        if "message" in data and "content" in data["message"]:
            title = data["message"]["content"].strip()
        elif "response" in data:
            title = data["response"].strip()

        title = title.replace('"', '').replace("'", "").strip()
        if len(title) > 60:
            title = title[:57] + "..."
        if title:
            return title
    except Exception as e:
        print(f"Title generation failed: {e}")

    fallback = user_message.strip()[:50]
    return fallback + "..." if len(fallback) == 50 else fallback


# ====================== AUTH ENDPOINTS ======================
@app.post("/signup")
async def signup(request: SignupRequest):
    users = _load_users()
    if any(u["fishermanId"] == request.fishermanId for u in users):
        raise HTTPException(status_code=409, detail="Fisherman ID already registered.")
    users.append({
        "fishermanId":    request.fishermanId,
        "name":           request.name,
        "country":        request.country,
        "location":       request.location,
        "password_hash":  _hash_password(request.password),
        "status":         "pending",
        "created_at":     datetime.now(timezone.utc).isoformat(),
    })
    _save_users(users)
    return {"status": "pending", "message": "Account submitted for approval. Please wait for admin review."}


@app.post("/login")
async def login(request: LoginRequest):
    users = _load_users()
    user  = next((u for u in users if u["fishermanId"] == request.fishermanId), None)
    if not user or user["password_hash"] != _hash_password(request.password):
        raise HTTPException(status_code=401, detail="Invalid Fisherman ID or password.")
    if user["status"] == "pending":
        raise HTTPException(status_code=403, detail="Your account is pending admin approval.")
    if user["status"] == "rejected":
        raise HTTPException(status_code=403, detail="Your account has been rejected. Please contact support.")
    return {
        "status":      "approved",
        "name":        user["name"],
        "fishermanId": user["fishermanId"],
        "country":     user["country"],
        "location":    user["location"],
    }


# ====================== ADMIN USER MANAGEMENT ======================
@app.post("/admin/verify")
async def verify_admin(_: None = Depends(require_admin)):
    return {"status": "ok"}


@app.get("/admin/pending-users")
async def get_pending_users(_: None = Depends(require_admin)):
    users   = _load_users()
    pending = [
        {k: v for k, v in u.items() if k != "password_hash"}
        for u in users if u["status"] == "pending"
    ]
    return pending


@app.post("/admin/approve/{fisherman_id}")
async def approve_user(fisherman_id: str, _: None = Depends(require_admin)):
    users = _load_users()
    user  = next((u for u in users if u["fishermanId"] == fisherman_id), None)
    if not user:
        raise HTTPException(status_code=404, detail="User not found.")
    user["status"] = "approved"
    _save_users(users)
    return {"status": "approved", "fishermanId": fisherman_id}


@app.post("/admin/reject/{fisherman_id}")
async def reject_user(fisherman_id: str, _: None = Depends(require_admin)):
    users = _load_users()
    user  = next((u for u in users if u["fishermanId"] == fisherman_id), None)
    if not user:
        raise HTTPException(status_code=404, detail="User not found.")
    user["status"] = "rejected"
    _save_users(users)
    return {"status": "rejected", "fishermanId": fisherman_id}


# ====================== GOOGLE CLOUD SPEECH-TO-TEXT ======================
@app.post("/transcribe")
async def transcribe_audio(
    audio: UploadFile = File(...),
    x_fisherman_id: str = Header(...)
):
    await require_approved_user(x_fisherman_id)

    audio_content = await audio.read()
    content_type  = (audio.content_type or "audio/webm").lower()
    encoding = (
        gcp_speech.RecognitionConfig.AudioEncoding.OGG_OPUS
        if "ogg" in content_type
        else gcp_speech.RecognitionConfig.AudioEncoding.WEBM_OPUS
    )

    try:
        recognition_audio = gcp_speech.RecognitionAudio(content=audio_content)
        config = gcp_speech.RecognitionConfig(
            encoding=encoding,
            language_code="bn-BD",
            alternative_language_codes=["en-US"],
            enable_automatic_punctuation=True,
            model="latest_long",
        )
        response = await asyncio.to_thread(
            _get_speech_client().recognize,
            config=config,
            audio=recognition_audio,
        )

        if not response.results:
            return {"text": "", "language": "en"}

        transcript = " ".join(
            result.alternatives[0].transcript
            for result in response.results
        )
        detected_lang_bcp47 = response.results[0].language_code
        lang = "bn" if detected_lang_bcp47.startswith("bn") else "en"
        return {"text": transcript.strip(), "language": lang}

    except Exception as e:
        print(f"Google Cloud STT error: {e}")
        raise HTTPException(status_code=500, detail=str(e))


# ====================== CHAT HISTORY ======================
@app.get("/chats")
async def get_user_chats(x_fisherman_id: str = Header(...)):
    await require_approved_user(x_fisherman_id)
    chats = [c for c in _load_chats() if c.get("user_id") == x_fisherman_id]
    chats.sort(key=lambda c: (not c.get("pinned", False), c.get("updated_at", "")), reverse=True)
    return chats[:50]


@app.post("/chats")
async def create_new_chat(x_fisherman_id: str = Header(...)):
    await require_approved_user(x_fisherman_id)
    now = _now_iso()
    chat_doc = {
        "chat_id":    str(uuid.uuid4()),
        "user_id":    x_fisherman_id,
        "title":      "নতুন চ্যাট",
        "messages":   [],
        "pinned":     False,
        "created_at": now,
        "updated_at": now,
    }
    chats = _load_chats()
    chats.append(chat_doc)
    _save_chats(chats)
    return {"chat_id": chat_doc["chat_id"], "title": "নতুন চ্যাট"}


@app.delete("/chats/{chat_id}")
async def delete_chat(chat_id: str, x_fisherman_id: str = Header(...)):
    await require_approved_user(x_fisherman_id)
    chats = _load_chats()
    chat = next((c for c in chats if c["chat_id"] == chat_id), None)
    if not chat:
        raise HTTPException(status_code=404, detail="Chat not found")
    if chat.get("user_id") != x_fisherman_id:
        raise HTTPException(status_code=403, detail="You do not have permission to delete this chat")
    _save_chats([c for c in chats if c["chat_id"] != chat_id])
    return {"status": "deleted", "message": "Chat successfully deleted"}


@app.get("/chats/{chat_id}")
async def get_chat_by_id(chat_id: str, x_fisherman_id: str = Header(...)):
    await require_approved_user(x_fisherman_id)
    chats = _load_chats()
    chat = next((c for c in chats if c["chat_id"] == chat_id and c.get("user_id") == x_fisherman_id), None)
    if not chat:
        raise HTTPException(status_code=404, detail="Chat not found or no permission")
    return chat


@app.put("/chats/{chat_id}/title")
async def update_chat_title(chat_id: str, body: TitleUpdate, x_fisherman_id: str = Header(...)):
    await require_approved_user(x_fisherman_id)
    chats = _load_chats()
    chat = next((c for c in chats if c["chat_id"] == chat_id and c.get("user_id") == x_fisherman_id), None)
    if not chat:
        raise HTTPException(status_code=404, detail="Chat not found or no permission")
    chat["title"] = body.title.strip() or "Untitled Chat"
    _save_chats(chats)
    return {"status": "success", "title": chat["title"]}


@app.put("/chats/{chat_id}/pin")
async def toggle_pin_chat(chat_id: str, body: PinUpdate, x_fisherman_id: str = Header(...)):
    await require_approved_user(x_fisherman_id)
    chats = _load_chats()
    chat = next((c for c in chats if c["chat_id"] == chat_id and c.get("user_id") == x_fisherman_id), None)
    if not chat:
        raise HTTPException(status_code=404, detail="Chat not found or no permission")
    chat["pinned"] = body.pinned
    _save_chats(chats)
    return {"status": "success", "pinned": body.pinned}


# ====================== CHAT MESSAGE SAVING ======================
def save_chat_message(fisherman_id: str, chat_id: str, user_message: str, bot_reply: str):
    chats = _load_chats()
    chat = next((c for c in chats if c["chat_id"] == chat_id and c.get("user_id") == fisherman_id), None)
    if not chat:
        raise HTTPException(status_code=404, detail="Chat not found")
    now = _now_iso()
    chat["messages"].extend([
        {"sender": "user", "content": user_message, "timestamp": now},
        {"sender": "bot",  "content": bot_reply,    "timestamp": now},
    ])
    chat["updated_at"] = now
    _save_chats(chats)


# ====================== MAIN CHAT ENDPOINT ======================
@app.post("/chat")
async def chat_endpoint(request: ChatRequest, x_fisherman_id: str = Header(...)):
    fisherman_id = await require_approved_user(x_fisherman_id)
    user_message = request.message.strip()
    chat_id      = request.chat_id

    detected_lang   = detect_language(user_message)
    is_bangla       = detected_lang == "bn"
    english_message = translate(user_message, "bn", "en") if is_bangla else user_message

    kg_context = await asyncio.to_thread(query_knowledge_graph, english_message)
    print("\n=== DEBUG: CONTEXT SENT TO LLM ===")
    print(kg_context)
    print("==================================\n")

   
    async def auto_update_title_if_default(reply_text: str):
        chats = _load_chats()
        chat = next((c for c in chats if c["chat_id"] == chat_id), None)
        if chat and chat.get("title") == "নতুন চ্যাট":
            new_title = await generate_chat_title(user_message, reply_text)
            if new_title:
                chat["title"] = new_title
                _save_chats(chats)

    if not kg_context:
        fallback_reply = "এই তথ্য আমার কাছে এখন নেই।" if is_bangla else "I don't have that information right now."
        save_chat_message(fisherman_id, chat_id, user_message, fallback_reply)
        
        
        await auto_update_title_if_default(fallback_reply)
        
        return {"reply": fallback_reply}

    llm_messages = [
        {
            "role": "system", 
            "content": f"{SYSTEM_PROMPT}\n\n[DATABASE FACTS]\n{kg_context}"
        },
        {
            "role": "user", 
            "content": english_message
        }
    ]

    try:
        response = await asyncio.to_thread(
            requests.post,
            OLLAMA_URL,
            json={
                "model": MODEL_NAME,
                "messages": llm_messages,
                "stream": False,
                "options": {"temperature": 0.3} 
            },
            timeout=15
        )
        response.raise_for_status()
        data = response.json()
        
        bot_reply_en = ""
        if "message" in data and "content" in data["message"]:
            bot_reply_en = data["message"]["content"].strip()
        elif "response" in data:
            bot_reply_en = data["response"].strip()

        final_reply = translate(bot_reply_en, "en", "bn") if is_bangla else bot_reply_en

        save_chat_message(fisherman_id, chat_id, user_message, final_reply)
        
        
        await auto_update_title_if_default(final_reply)
        
        return {"reply": final_reply}

    except Exception as e:
        print(f"[LLM GENERATION FAILED]: {e}")
        error_reply = "দুঃখিত, একটি অভ্যন্তরীণ সমস্যা হয়েছে।" if is_bangla else "Sorry, an internal error occurred."
        raise HTTPException(status_code=500, detail=str(error_reply))

# ====================== FEEDBACK ======================
@app.post("/feedback")
async def feedback(request: FeedbackRequest, x_fisherman_id: str = Header(...)):
    await require_approved_user(x_fisherman_id)
    feedbacks = _load_feedbacks()
    feedbacks.append({
        "type":          request.type,
        "reason":        request.reason,
        "comments":      request.comments,
        "message":       request.message,
        "userQuestion":  request.userQuestion,
        "fishermanId":   x_fisherman_id,
        "timestamp":     datetime.now(timezone.utc).isoformat(),
    })
    _save_feedbacks(feedbacks)
    return {"status": "ok"}


@app.get("/feedbacks")
async def get_feedbacks(_: None = Depends(require_admin)):
    return _load_feedbacks()


# ====================== KNOWLEDGE GRAPH ADMIN ======================
@app.get("/admin/graph/search")
async def search_graph_nodes(q: str = "", _: None = Depends(require_admin)):
    results = []
    with neo4j_driver.session() as session:
        keywords = [w for w in q.lower().split() if len(w) > 2] if q.strip() else [""]
        seen = set()
        for keyword in keywords[:5]:
            cypher = (
                "MATCH (n) WHERE any(prop in keys(n) WHERE toLower(toString(n[prop])) CONTAINS $kw) "
                "OPTIONAL MATCH (n)-[r]->(m) "
                "RETURN n, collect({relId: elementId(r), type: type(r), targetId: elementId(m), targetProps: properties(m)}) as rels "
                "LIMIT 20"
            ) if keyword else (
                "MATCH (n) OPTIONAL MATCH (n)-[r]->(m) "
                "RETURN n, collect({relId: elementId(r), type: type(r), targetId: elementId(m), targetProps: properties(m)}) as rels "
                "LIMIT 20"
            )
            rows = session.run(cypher, kw=keyword)
            for record in rows:
                node = record["n"]
                nid  = _get_element_id(node)
                if nid in seen:
                    continue
                seen.add(nid)
                rels = [r for r in record["rels"] if r.get("type") is not None]
                results.append({
                    "nodeId":        nid,
                    "labels":        list(node.labels),
                    "properties":    dict(node),
                    "relationships": [
                        {
                            "relId":       r["relId"],
                            "type":        r["type"],
                            "targetId":    r["targetId"],
                            "targetProps": dict(r["targetProps"]) if r["targetProps"] else {},
                        }
                        for r in rels
                    ],
                })
    return results


@app.post("/admin/graph/node")
async def create_graph_node(request: CreateNodeRequest, _: None = Depends(require_admin)):
    label = _validate_identifier(request.label)
    with neo4j_driver.session() as session:
        result = session.run(
            f"CREATE (n:{label} $props) RETURN elementId(n) as nodeId",
            props=request.properties,
        )
        record = result.single()
        return {"nodeId": record["nodeId"]}


@app.put("/admin/graph/node")
async def update_graph_node(request: UpdateNodeRequest, _: None = Depends(require_admin)):
    with neo4j_driver.session() as session:
        result = session.run(
            "MATCH (n) WHERE elementId(n) = $nid SET n += $props RETURN elementId(n) as nodeId",
            nid=request.node_id,
            props=request.properties,
        )
        if not result.single():
            raise HTTPException(status_code=404, detail="Node not found.")
    return {"status": "updated"}


@app.delete("/admin/graph/node")
async def delete_graph_node(node_id: str, _: None = Depends(require_admin)):
    with neo4j_driver.session() as session:
        session.run(
            "MATCH (n) WHERE elementId(n) = $nid DETACH DELETE n",
            nid=node_id,
        )
    return {"status": "deleted"}


@app.post("/admin/graph/relationship")
async def create_graph_relationship(request: CreateRelationshipRequest, _: None = Depends(require_admin)):
    rel_type = _validate_identifier(request.rel_type)
    with neo4j_driver.session() as session:
        result = session.run(
            f"MATCH (a), (b) WHERE elementId(a) = $from_id AND elementId(b) = $to_id "
            f"CREATE (a)-[r:{rel_type} $props]->(b) RETURN elementId(r) as relId",
            from_id=request.from_id,
            to_id=request.to_id,
            props=request.properties,
        )
        record = result.single()
        if not record:
            raise HTTPException(status_code=404, detail="One or both nodes not found.")
        return {"relId": record["relId"]}


@app.delete("/admin/graph/relationship")
async def delete_graph_relationship(rel_id: str, _: None = Depends(require_admin)):
    with neo4j_driver.session() as session:
        session.run(
            "MATCH ()-[r]-() WHERE elementId(r) = $rid DELETE r",
            rid=rel_id,
        )
    return {"status": "deleted"}

# ====================== USER KNOWLEDGE GRAPH CONTRIBUTION ======================
class ContributeRequest(BaseModel):
    subject: str
    relation: str
    object_: str
    context: str = ""

CONTRIBUTIONS_FILE = Path("contributions.json")

def _load_contributions() -> list:
    if not CONTRIBUTIONS_FILE.exists():
        return []
    return json.loads(CONTRIBUTIONS_FILE.read_text(encoding="utf-8"))

def _save_contributions(contributions: list) -> None:
    CONTRIBUTIONS_FILE.write_text(json.dumps(contributions, indent=2), encoding="utf-8")


@app.post("/contribute")
async def contribute_knowledge(request: ContributeRequest, x_fisherman_id: str = Header(...)):
    await require_approved_user(x_fisherman_id)
    if not request.subject.strip() or not request.relation.strip() or not request.object_.strip():
        raise HTTPException(status_code=400, detail="Subject, relation, and object are required.")
    import time
    contributions = _load_contributions()
    contribution = {
        "id": f"contrib_{int(time.time() * 1000)}",
        "fishermanId": x_fisherman_id,
        "subject": request.subject.strip(),
        "relation": request.relation.strip().upper().replace(" ", "_"),
        "object": request.object_.strip(),
        "context": request.context.strip(),
        "status": "pending",
        "submitted_at": datetime.now(timezone.utc).isoformat(),
    }
    contributions.append(contribution)
    _save_contributions(contributions)
    return {"status": "pending", "message": "Thank you! Your contribution has been submitted for admin review."}


@app.get("/admin/contributions")
async def get_contributions(status: str = "pending", _: None = Depends(require_admin)):
    contributions = _load_contributions()
    return [c for c in contributions if c.get("status") == status]


@app.post("/admin/contributions/review")
async def review_contribution(contribution_id: str, action: str, _: None = Depends(require_admin)):
    if action not in ("approve", "reject"):
        raise HTTPException(status_code=400, detail="action must be 'approve' or 'reject'.")
    contributions = _load_contributions()
    contribution = next((c for c in contributions if c["id"] == contribution_id), None)
    if not contribution:
        raise HTTPException(status_code=404, detail="Contribution not found.")

    if action == "approve":
        def to_label(s: str) -> str:
            clean = re.sub(r"[^A-Za-z0-9 ]", "", s).title().replace(" ", "_")
            return clean if re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", clean) else "Entity"

        subj_label = to_label(contribution["subject"])
        obj_label  = to_label(contribution["object"])
        rel_type   = _validate_identifier(
            re.sub(r"[^A-Za-z0-9_]", "_", contribution["relation"])
        )
        with neo4j_driver.session() as session:
            session.run(
                f"""
                MERGE (a:{subj_label} {{name: $subj_name}})
                MERGE (b:{obj_label}  {{name: $obj_name}})
                MERGE (a)-[r:{rel_type}]->(b)
                ON CREATE SET r.context = $ctx,
                              r.contributed_by = $uid,
                              r.created_at = $ts
                """,
                subj_name=contribution["subject"],
                obj_name=contribution["object"],
                ctx=contribution.get("context", ""),
                uid=contribution["fishermanId"],
                ts=datetime.now(timezone.utc).isoformat(),
            )
        contribution["status"] = "approved"
    else:
        contribution["status"] = "rejected"

    _save_contributions(contributions)
    return {"status": contribution["status"], "contribution_id": contribution_id}

# ====================== CLOUDFLARE TUNNEL ======================
_tunnel_process: subprocess.Popen | None = None
_tunnel_url: str | None = None


def _monitor_tunnel_stderr(proc: subprocess.Popen) -> None:
    global _tunnel_url
    url_pattern = re.compile(r'https://[a-z0-9\-]+\.trycloudflare\.com')
    for line in iter(proc.stderr.readline, b''):
        line_str = line.decode('utf-8', errors='replace').strip()
        if line_str:
            print(f'[cloudflared] {line_str}')
        if _tunnel_url is None:
            m = url_pattern.search(line_str)
            if m:
                _tunnel_url = m.group(0)


@app.get('/tunnel/status')
async def get_tunnel_status():
    running = _tunnel_process is not None and _tunnel_process.poll() is None
    s = _load_settings()
    named = bool(s.get('tunnel_token', '').strip())
    return {'running': running, 'url': _tunnel_url if running else None, 'mode': 'named' if named else 'quick'}


@app.post('/tunnel/start')
async def start_tunnel():
    global _tunnel_process, _tunnel_url
    if _tunnel_process and _tunnel_process.poll() is None:
        return {'status': 'already_running', 'url': _tunnel_url}

    s = _load_settings()
    token    = s.get('tunnel_token', '').strip()
    hostname = s.get('tunnel_hostname', '').strip()
    named    = bool(token)

    _tunnel_url = None
    cmd = (
        ['cloudflared', 'tunnel', 'run', '--token', token]
        if named
        else ['cloudflared', 'tunnel', '--url', 'http://localhost:8000']
    )
    popen_kwargs = dict(args=cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    if sys.platform == 'win32':
        popen_kwargs['creationflags'] = subprocess.CREATE_NO_WINDOW
    try:
        proc = subprocess.Popen(**popen_kwargs)
    except FileNotFoundError:
        raise HTTPException(
            status_code=500,
            detail=(
                'cloudflared binary not found. Download it from '
                'https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/downloads/ '
                'and make sure it is on your PATH.'
            ),
        )
    _tunnel_process = proc
    threading.Thread(target=_monitor_tunnel_stderr, args=(proc,), daemon=True).start()

    if named:
        # Named tunnel: wait a few seconds for it to connect, then use the entered hostname as the URL
        await asyncio.sleep(4)
        if proc.poll() is not None:
            raise HTTPException(status_code=500, detail='cloudflared exited unexpectedly. Check your tunnel token.')
        url = ('https://' + hostname) if hostname and not hostname.startswith('http') else hostname
        _tunnel_url = url or 'Named tunnel active'
    else:
        # Quick tunnel: parse the trycloudflare.com URL from stderr
        for _ in range(30):
            await asyncio.sleep(0.5)
            if _tunnel_url:
                break
        if proc.poll() is not None:
            _tunnel_url = None
            raise HTTPException(status_code=500, detail='cloudflared exited unexpectedly. Check that cloudflared is installed correctly.')

    return {'status': 'running' if _tunnel_url else 'starting', 'url': _tunnel_url, 'mode': 'named' if named else 'quick'}


@app.post('/tunnel/stop')
async def stop_tunnel():
    global _tunnel_process, _tunnel_url
    if _tunnel_process:
        try:
            _tunnel_process.terminate()
        except Exception:
            pass
        _tunnel_process = None
    _tunnel_url = None
    return {'status': 'stopped'}


# ====================== SETTINGS ENDPOINTS ======================
class SettingsRequest(BaseModel):
    neo4j_mode:           str = "local"
    neo4j_uri:            str
    neo4j_user:           str
    neo4j_password:       str
    neo4j_cloud_uri:      str = ""
    neo4j_cloud_user:     str = ""
    neo4j_cloud_password: str = ""
    tunnel_hostname:      str = ""
    tunnel_token:         str = ""
    ollama_url:           str
    model_name:           str
    google_creds_path:    str = ""
    system_prompt:        str = ""


@app.get("/settings")
async def get_settings(_: None = Depends(require_admin)):
    s = _load_settings()
    return s


@app.post("/settings")
async def update_settings(request: SettingsRequest, _: None = Depends(require_admin)):
    data = request.dict()
    _save_settings_file(data)
    try:
        _apply_settings(data)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Settings saved but failed to reconnect: {e}")
    return {"status": "ok"}


@app.on_event("shutdown")
async def shutdown():
    if neo4j_driver:
        neo4j_driver.close()
    if _tunnel_process and _tunnel_process.poll() is None:
        try:
            _tunnel_process.terminate()
        except Exception:
            pass
