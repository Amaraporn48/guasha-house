import os
import re
import datetime
import io
import base64
import shutil
import uuid
from typing import List, Optional, Dict
import jwt
import bcrypt
try:
    from PIL import Image, ImageOps
except ImportError:
    Image = None
    ImageOps = None
from fastapi import FastAPI, Depends, HTTPException, status, Request, Form, Cookie, UploadFile, File
from fastapi.responses import HTMLResponse, RedirectResponse, JSONResponse, Response
from starlette.exceptions import HTTPException as StarletteHTTPException
from urllib.parse import quote
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session, joinedload
from sqlalchemy import text, and_, or_, func
from sqlalchemy.exc import IntegrityError

import json
from database import engine, SessionLocal, init_db, User, Customer, Vendor, Product, Document, DocumentItem, Expense, Branch, VideoCourse, AuditLog, SlideBanner, SiteSetting

def safe_migrate_columns():
    is_pg = "postgresql" in str(engine.url).lower()
    cols = [
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS token_version INTEGER DEFAULT 1;" if is_pg else "ALTER TABLE users ADD COLUMN token_version INTEGER DEFAULT 1;",
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS signature_url TEXT;" if is_pg else "ALTER TABLE users ADD COLUMN signature_url TEXT;",
        "ALTER TABLE documents ADD COLUMN IF NOT EXISTS signature_url TEXT;" if is_pg else "ALTER TABLE documents ADD COLUMN signature_url TEXT;",
        "ALTER TABLE video_courses ADD COLUMN IF NOT EXISTS thumbnail_url VARCHAR;" if is_pg else "ALTER TABLE video_courses ADD COLUMN thumbnail_url VARCHAR;",
        "ALTER TABLE expenses ADD COLUMN IF NOT EXISTS payment_method VARCHAR DEFAULT 'transfer';" if is_pg else "ALTER TABLE expenses ADD COLUMN payment_method VARCHAR DEFAULT 'transfer';",
        "ALTER TABLE expenses ADD COLUMN IF NOT EXISTS attachments_json TEXT;" if is_pg else "ALTER TABLE expenses ADD COLUMN attachments_json TEXT;"
    ]
    for sql in cols:
        try:
            with engine.connect() as conn:
                conn.execute(text(sql))
                conn.commit()
        except Exception:
            pass

# Initialize database safely with migrations
try:
    safe_migrate_columns()
except Exception as e:
    print(f"safe_migrate_columns notice: {e}")

try:
    init_db()
except Exception as e:
    print(f"init_db notice: {e}")

# Secret configurations for JWT
JWT_SECRET_ENV = os.getenv("JWT_SECRET_KEY")
if JWT_SECRET_ENV and JWT_SECRET_ENV.strip():
    SECRET_KEY = JWT_SECRET_ENV.strip()
else:
    # Reliable default key so server boots seamlessly on Hostinger, Vercel, and local
    SECRET_KEY = "guasha_house_secure_production_key_2026_default_fallback"

ALGORITHM = "HS256"

app = FastAPI(title="Guasha House Billing System")

@app.get("/health")
@app.get("/api/health")
def health_check():
    return {"status": "ok", "app": "Guasha House", "time": datetime.datetime.utcnow().isoformat()}

# Base directory for reliable relative path resolution in Vercel/serverless environments
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
STATIC_DIR = os.path.join(BASE_DIR, "static")
TEMPLATES_DIR = os.path.join(BASE_DIR, "templates")

# Ensure upload directories exist safely
for path in [
    os.path.join(STATIC_DIR, "uploads", "slips"),
    os.path.join(STATIC_DIR, "uploads", "branches"),
    os.path.join(STATIC_DIR, "uploads", "products"),
    os.path.join(STATIC_DIR, "uploads", "banners"),
    os.path.join(STATIC_DIR, "uploads", "videos")
]:
    try:
        os.makedirs(path, exist_ok=True)
    except Exception:
        pass

# Mount static files and templates using absolute paths
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
templates = Jinja2Templates(directory=TEMPLATES_DIR)

PUBLIC_CACHE_API_PATHS = {"/api/banners", "/api/products", "/api/branches", "/api/regions", "/api/videos", "/api/settings"}

@app.middleware("http")
async def add_security_and_cache_headers(request: Request, call_next):
    """Add baseline security headers and Cache-Control for static/public assets."""
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("Content-Security-Policy", "frame-ancestors 'self'")
    response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")

    path = request.url.path
    if "Cache-Control" not in response.headers:
        if path.startswith("/static/"):
            response.headers["Cache-Control"] = "public, max-age=86400"
        elif path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
    return response

@app.exception_handler(StarletteHTTPException)
async def custom_http_exception_handler(request: Request, exc: StarletteHTTPException):
    """Return JSON for API errors and a user-friendly Thai 404 page for browser routes."""
    if exc.status_code == 404 and not request.url.path.startswith("/api/"):
        html_404 = """<!DOCTYPE html>
<html lang="th">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>ไม่พบหน้าที่ต้องการ (404) - Guasha House</title>
    <style>
        body { font-family: 'Sarabun', sans-serif; background: #fbfaf7; color: #1a1a1a; margin: 0; min-height: 100vh; display: flex; align-items: center; justify-content: center; padding: 24px; }
        .card { background: #fff; border: 1px solid #f5f2eb; border-radius: 24px; padding: 40px 32px; max-width: 460px; width: 100%; text-align: center; box-shadow: 0 10px 30px rgba(0,0,0,0.06); }
        .code { font-size: 56px; font-weight: 800; color: #c5a880; line-height: 1; margin-bottom: 12px; }
        h1 { font-size: 22px; margin: 0 0 10px; }
        p { font-size: 14px; color: #666; line-height: 1.6; margin: 0 0 24px; }
        a { display: inline-block; background: #1a1a1a; color: #fff; text-decoration: none; padding: 12px 28px; border-radius: 9999px; font-weight: 600; font-size: 14px; }
        a:hover { background: #b39268; }
    </style>
</head>
<body>
    <div class="card">
        <div class="code">404</div>
        <h1>ไม่พบหน้าที่คุณต้องการ</h1>
        <p>ขออภัย ลิงก์หรือหน้าเว็บที่คุณเปิดอาจถูกย้ายหรือไม่มีอยู่ในระบบ</p>
        <a href="/">กลับหน้าหลัก (Guasha House)</a>
    </div>
</body>
</html>"""
        return HTMLResponse(content=html_404, status_code=404)
    return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})

def _serve_data_uri_image(data_uri: str, max_width: int = 1440) -> Optional[Response]:
    """Decode a data:image/... URI, compress/resize if oversized, and return a cacheable Response."""
    if not data_uri or not data_uri.startswith("data:image/") or "," not in data_uri:
        return None
    header, b64_data = data_uri.split(",", 1)
    mime = header.split(";")[0].replace("data:", "") or "image/jpeg"
    try:
        raw = base64.b64decode(b64_data)
    except Exception:
        return None

    if Image is not None and len(raw) > 250 * 1024 and "svg" not in mime:
        try:
            img = Image.open(io.BytesIO(raw))
            img = ImageOps.exif_transpose(img)
            if img.width > max_width:
                new_h = int(img.height * max_width / img.width)
                img = img.resize((max_width, new_h), Image.Resampling.LANCZOS)
            out = io.BytesIO()
            if img.mode in ("RGBA", "LA", "P"):
                img.save(out, format="WEBP", quality=82, method=4)
                mime = "image/webp"
            else:
                img.convert("RGB").save(out, format="JPEG", quality=82, optimize=True)
                mime = "image/jpeg"
            raw = out.getvalue()
        except Exception:
            pass

    return Response(content=raw, media_type=mime, headers={"Cache-Control": "public, max-age=86400"})

def cleanup_missing_upload_urls():
    """
    Auto-repairs broken image URLs stored in the persistent PostgreSQL DB from past ephemeral container builds.
    If an image points to a local file in /static/uploads/... that was wiped by Railway redeployment,
    replace it with a sensible default so visitors never see a broken image icon.
    """
    try:
        with SessionLocal() as db:
            for b in db.query(Branch).all():
                if b.image_url and b.image_url.startswith("/static/uploads/"):
                    local_rel = b.image_url.lstrip("/")
                    rel_path = local_rel[len("static/"):] if local_rel.startswith("static/") else local_rel
                    full_path = os.path.join(STATIC_DIR, rel_path)
                    if not os.path.exists(full_path):
                        b.image_url = "https://images.unsplash.com/photo-1600334129128-685c5582fd35?auto=format&fit=crop&w=600&q=80"
            
            for banner in db.query(SlideBanner).all():
                if banner.image_url and banner.image_url.startswith("/static/uploads/"):
                    local_rel = banner.image_url.lstrip("/")
                    rel_path = local_rel[len("static/"):] if local_rel.startswith("static/") else local_rel
                    full_path = os.path.join(STATIC_DIR, rel_path)
                    if not os.path.exists(full_path):
                        banner.image_url = "/static/banner1.png"

            for p in db.query(Product).all():
                if p.image_url and p.image_url.startswith("/static/uploads/"):
                    local_rel = p.image_url.lstrip("/")
                    rel_path = local_rel[len("static/"):] if local_rel.startswith("static/") else local_rel
                    full_path = os.path.join(STATIC_DIR, rel_path)
                    if not os.path.exists(full_path):
                        p.image_url = ""

            for v in db.query(VideoCourse).all():
                if v.thumbnail_url and v.thumbnail_url.startswith("/static/uploads/"):
                    local_rel = v.thumbnail_url.lstrip("/")
                    rel_path = local_rel[len("static/"):] if local_rel.startswith("static/") else local_rel
                    full_path = os.path.join(STATIC_DIR, rel_path)
                    if not os.path.exists(full_path):
                        v.thumbnail_url = ""

            db.commit()
    except Exception as e:
        print(f"cleanup_missing_upload_urls notice: {e}")

try:
    cleanup_missing_upload_urls()
except Exception:
    pass

def process_uploaded_image(file: UploadFile, max_dimension: int = 3840, quality: int = 95) -> str:
    """
    Saves image with 100% original sharpness and quality, exactly as if dragged directly into the folder.
    Encodes the original bytes directly as a persistent Data URL in PostgreSQL so it never loses quality
    and is never deleted on container redeployments.
    """
    file.file.seek(0)
    content = file.file.read()
    file_size = len(content)
    
    # Detect proper mime type
    ext = os.path.splitext(file.filename or "")[1].lower().replace(".", "")
    if ext in ["jpg", "jpeg"]:
        mime = "image/jpeg"
    elif ext == "png":
        mime = "image/png"
    elif ext == "webp":
        mime = "image/webp"
    else:
        mime = f"image/{ext}" if ext else "image/jpeg"

    # If the file is <= 10MB, keep 100% UNTOUCHED ORIGINAL BYTES!
    # No compression, no resampling, no downscaling — crystal clear original!
    if file_size <= 10 * 1024 * 1024:
        b64_str = base64.b64encode(content).decode("utf-8")
        return f"data:{mime};base64,{b64_str}"

    # For exceptionally large files (> 10MB), compress at 4K ultra-sharp quality 95
    try:
        if Image is not None:
            image = Image.open(io.BytesIO(content))
            if ImageOps is not None:
                image = ImageOps.exif_transpose(image)
            image.thumbnail((max_dimension, max_dimension), Image.Resampling.LANCZOS)
            out = io.BytesIO()
            fmt = "PNG" if mime == "image/png" else "JPEG"
            if fmt == "JPEG" and image.mode in ("RGBA", "P"):
                image = image.convert("RGB")
            image.save(out, format=fmt, quality=quality)
            b64_str = base64.b64encode(out.getvalue()).decode("utf-8")
            return f"data:{mime};base64,{b64_str}"
    except Exception as e:
        print(f"Image processing notice: {e}")

    b64_str = base64.b64encode(content).decode("utf-8")
    return f"data:{mime};base64,{b64_str}"

# Helper function to get DB Session
def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

# Password hashing utilities
def hash_password(password: str) -> str:
    salt = bcrypt.gensalt()
    return bcrypt.hashpw(password.encode('utf-8'), salt).decode('utf-8')

def verify_password(plain_password: str, hashed_password: str) -> bool:
    try:
        return bcrypt.checkpw(plain_password.encode('utf-8'), hashed_password.encode('utf-8'))
    except Exception:
        return False

# Security Audit Logging System
def create_audit_log(
    db: Session,
    action: str,
    target_type: Optional[str] = None,
    target_id: Optional[str] = None,
    result: str = "success",
    details: Optional[str] = None,
    user: Optional[User] = None,
    user_id: Optional[int] = None,
    username: Optional[str] = None,
    role: Optional[str] = None,
    request: Optional[Request] = None
):
    """
    Safely creates an immutable audit trail entry for important system operations.
    Strictly sanitizes details to NEVER record passwords, tokens, or secret keys.
    """
    try:
        ip_addr = None
        user_agent_str = None
        if request:
            forwarded = request.headers.get("X-Forwarded-For")
            if forwarded:
                ip_addr = forwarded.split(",")[0].strip()
            elif request.headers.get("X-Real-IP"):
                ip_addr = request.headers.get("X-Real-IP").strip()
            elif request.client:
                ip_addr = request.client.host
            user_agent_str = request.headers.get("User-Agent", "")[:255]

        uid = user.id if user else user_id
        uname = user.username if user else username
        urole = user.role if user else role

        clean_details = str(details) if details else None
        if clean_details:
            import re
            # Redact passwords, tokens, secrets from audit details
            for sensitive in ["password", "token", "secret", "hashed_password", "access_token", "cookie"]:
                clean_details = re.sub(rf'(?i)("{sensitive}"\s*:\s*")[^"]*(")', r'\1[REDACTED]\2', clean_details)

        log_entry = AuditLog(
            timestamp=datetime.datetime.utcnow(),
            user_id=uid,
            username=uname,
            role=urole or "anonymous",
            action=action.upper(),
            target_type=target_type,
            target_id=str(target_id) if target_id is not None else None,
            ip_address=ip_addr,
            user_agent=user_agent_str,
            result=result,
            details=clean_details
        )
        db.add(log_entry)
        db.commit()
    except Exception as e:
        print(f"Audit log exception: {e}")

# In-memory Login Rate Limiter / Brute-force Protection
FAILED_LOGIN_ATTEMPTS = {}
LOCKOUT_DURATION_SECONDS = 300 # 5 minutes
MAX_FAILED_LOGIN_ATTEMPTS = 5

def check_login_rate_limit(client_ip: str, username: str) -> None:
    now = datetime.datetime.utcnow()
    keys = [f"ip:{client_ip}", f"user:{username.strip().lower()}"]
    for k in keys:
        attempts = FAILED_LOGIN_ATTEMPTS.get(k, [])
        valid_attempts = [t for t in attempts if (now - t).total_seconds() < LOCKOUT_DURATION_SECONDS]
        FAILED_LOGIN_ATTEMPTS[k] = valid_attempts
        if len(valid_attempts) >= MAX_FAILED_LOGIN_ATTEMPTS:
            oldest = valid_attempts[0]
            remaining = int(LOCKOUT_DURATION_SECONDS - (now - oldest).total_seconds())
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=f"คุณป้อนรหัสผ่านผิดเกินกำหนด ({MAX_FAILED_LOGIN_ATTEMPTS} ครั้ง) กรุณารอ {max(remaining, 1)} วินาทีก่อนลองใหม่"
            )

def record_failed_login(client_ip: str, username: str) -> None:
    now = datetime.datetime.utcnow()
    for k in [f"ip:{client_ip}", f"user:{username.strip().lower()}"]:
        if k not in FAILED_LOGIN_ATTEMPTS:
            FAILED_LOGIN_ATTEMPTS[k] = []
        FAILED_LOGIN_ATTEMPTS[k].append(now)

def reset_failed_login(client_ip: str, username: str) -> None:
    for k in [f"ip:{client_ip}", f"user:{username.strip().lower()}"]:
        FAILED_LOGIN_ATTEMPTS.pop(k, None)

# Thai Baht wording converter
def bahttext(number: float) -> str:
    try:
        number = round(float(number), 2)
    except (ValueError, TypeError):
        return "ศูนย์บาทถ้วน"
        
    if number == 0:
        return "ศูนย์บาทถ้วน"
        
    parts = str(number).split('.')
    baht_part = int(parts[0])
    satang_part = int(parts[1]) if len(parts) > 1 else 0
    
    if len(parts) > 1 and len(parts[1]) == 1:
        satang_part = satang_part * 10

    thai_numbers = ["ศูนย์", "หนึ่ง", "สอง", "สาม", "สี่", "ห้า", "หก", "เจ็ด", "แปด", "เก้า"]
    thai_positions = ["", "สิบ", "ร้อย", "พัน", "หมื่น", "แสน", "ล้าน"]

    def convert_integer(n: int) -> str:
        if n == 0:
            return ""
        s = str(n)
        length = len(s)
        result = ""
        
        if length > 6:
            million_part = int(s[:-6])
            rem_part = int(s[-6:])
            return convert_integer(million_part) + "ล้าน" + convert_integer(rem_part)

        for i, digit in enumerate(s):
            digit_val = int(digit)
            pos = length - 1 - i
            
            if digit_val == 0:
                continue
            
            if pos == 0 and digit_val == 1 and length > 1:
                result += "เอ็ด"
            elif pos == 1:
                if digit_val == 1:
                    result += "สิบ"
                elif digit_val == 2:
                    result += "ยี่สิบ"
                else:
                    result += thai_numbers[digit_val] + "สิบ"
            else:
                result += thai_numbers[digit_val] + thai_positions[pos]
                
        return result

    baht_text = convert_integer(baht_part)
    satang_text = convert_integer(satang_part)

    result = ""
    if baht_text:
        result += baht_text + "บาท"
    if satang_text:
        result += satang_text + "สตางค์"
    else:
        if baht_text:
            result += "ถ้วน"
            
    return result

def remove_vat_from_existing_documents():
    """
    Since business is not VAT-registered, remove VAT 7% from existing documents,
    set total_amount_after_vat = total_amount_before_vat, vat_amount = 0.0,
    and update total_amount_text = bahttext(total_amount_before_vat).
    """
    try:
        with SessionLocal() as db:
            docs = db.query(Document).filter(
                or_(Document.vat_amount > 0, Document.total_amount_after_vat != Document.total_amount_before_vat)
            ).all()
            for doc in docs:
                doc.vat_amount = 0.0
                doc.total_amount_after_vat = doc.total_amount_before_vat
                doc.total_amount_text = bahttext(doc.total_amount_before_vat)
            if docs:
                db.commit()
                print(f"Updated {len(docs)} documents to remove VAT 7%.")
    except Exception as e:
        print(f"remove_vat_from_existing_documents notice: {e}")

try:
    remove_vat_from_existing_documents()
except Exception:
    pass

# Seeding database with initial data if empty
def seed_database():
    db = SessionLocal()
    try:
        # Check if users table is empty
        user_count = db.query(User).count()
        if user_count == 0:
            user1 = User(
                username="user1",
                hashed_password=hash_password("password123"),
                fullname="Account 1",
                role="staff"
            )
            user2 = User(
                username="user2",
                hashed_password=hash_password("password123"),
                fullname="Account 2",
                role="staff"
            )
            db.add_all([user1, user2])
            db.commit()
            print("Database seeded with default users: user1, user2")

        # Check if customers table is empty
        customer_count = db.query(Customer).count()
        if customer_count == 0:
            cust1 = Customer(
                name="บริษัท ก้าวหน้า ดีไซน์ จำกัด",
                address="123/45 ถนนพัฒนาการ แขวงสวนหลวง เขตสวนหลวง กรุงเทพฯ 10250",
                tax_id="0105561001234",
                phone="02-123-4567",
                email="contact@kaona.co.th",
                notes="ลูกค้าประจำ สั่งหินกัวซาล็อตใหญ่ทุกไตรมาส"
            )
            cust2 = Customer(
                name="บริษัท สุขใจ เฮลท์แคร์ จำกัด",
                address="88/8 ซอยลาดพร้าว 101 แขวงคลองจั่น เขตบางกะปิ กรุงเทพฯ 10240",
                tax_id="0105564009876",
                phone="089-765-4321",
                email="info@sukjai.com",
                notes="ใช้บริการคอร์สนวดตัวเป็นของขวัญให้พนักงาน"
            )
            db.add_all([cust1, cust2])
            db.commit()
            print("Database seeded with default customers")

        # Check if products table is empty
        product_count = db.query(Product).count()
        if product_count == 0:
            prod1 = Product(
                code="GS-001",
                name="คอร์สนวดหน้ากัวซายกกระชับ (Facial Guasha Lifting Course)",
                description="คอร์สนวดหน้ากัวซายกกระชับผิวหน้า 60 นาที ด้วยหินหยกและน้ำมันธรรมชาติบำรุงลึก",
                unit_price=1500.00,
                is_service=True,
                stock_quantity=0,
                image_url="https://images.unsplash.com/photo-1544367567-0f2fcb009e0b?auto=format&fit=crop&w=600&q=80"
            )
            prod2 = Product(
                code="GS-002",
                name="คอร์สนวดตัวกัวซาขับสารพิษ (Body Detox Guasha Course)",
                description="คอร์สขูดกัวซาแผ่นหลังและไหล่เพื่อกระตุ้นการไหลเวียนของโลหิตและขับพิษ 90 นาที",
                unit_price=1800.00,
                is_service=True,
                stock_quantity=0,
                image_url="https://images.unsplash.com/photo-1519699047748-de8e457a634e?auto=format&fit=crop&w=600&q=80"
            )
            prod3 = Product(
                code="GS-003",
                name="หินกัวซาหินคริสตัลพิงค์ควอตซ์ (Pink Quartz Guasha Stone)",
                description="หินกัวซาพิงค์ควอตซ์แท้รูปหัวใจ สำหรับนวดใบหน้าและลำคอ",
                unit_price=590.00,
                is_service=False,
                stock_quantity=50,
                image_url="https://images.unsplash.com/photo-1608248597279-f99d160bfcbc?auto=format&fit=crop&w=600&q=80"
            )
            prod4 = Product(
                code="GS-004",
                name="น้ำมันมะพร้าวสกัดเย็นสูตรบำรุงผิว (Extra Virgin Coconut Oil 250ml)",
                description="น้ำมันมะพร้าวบริสุทธิ์ 100% สำหรับการนวดตัวและบำรุงผิวพรรณ",
                unit_price=320.00,
                is_service=False,
                stock_quantity=80,
                image_url="https://images.unsplash.com/photo-1620916566398-39f1143ab7be?auto=format&fit=crop&w=600&q=80"
            )
            db.add_all([prod1, prod2, prod3, prod4])
            db.commit()
            print("Database seeded with default products")
            
        # Check if branches table is empty
        from database import Branch
        branch_count = db.query(Branch).count()
        if branch_count == 0:
            br1 = Branch(
                name="สาขากรุงเทพกรีฑา (สำนักงานใหญ่)",
                region="กรุงเทพฯ",
                address="199/4 ถนนกรุงเทพกรีฑา แขวงหัวหมาก เขตบางกะปิ กรุงเทพฯ 10240",
                phone="061-496-6361",
                map_pin="https://maps.google.com/?q=Guasha+House",
                image_url="https://images.unsplash.com/photo-1600334129128-685c5582fd35?auto=format&fit=crop&w=600&q=80"
            )
            br2 = Branch(
                name="สาขาเชียงใหม่ (นิมมาน)",
                region="ภาคเหนือ",
                address="12 ซอยนิมมานเหมินท์ 9 ต.สุเทพ อ.เมือง จ.เชียงใหม่ 50200",
                phone="053-123-456",
                map_pin="https://maps.google.com",
                image_url="https://images.unsplash.com/photo-1540555700478-4be289fbecef?auto=format&fit=crop&w=600&q=80"
            )
            br3 = Branch(
                name="สาขาหาดใหญ่",
                region="ภาคใต้",
                address="45 ถนนเสน่หานุสรณ์ ต.หาดใหญ่ อ.หาดใหญ่ จ.สงขลา 90110",
                phone="074-987-654",
                map_pin="https://maps.google.com",
                image_url="https://images.unsplash.com/photo-1519699047748-de8e457a634e?auto=format&fit=crop&w=600&q=80"
            )
            db.add_all([br1, br2, br3])
            db.commit()
            print("Database seeded with default branches")

        # Check if video_courses table is empty
        video_count = db.query(VideoCourse).count()
        if video_count == 0:
            v1 = VideoCourse(
                title="เทคนิคการนวดกัวซายกกระชับใบหน้า (Facial Guasha Lifting)",
                category="กัวซาใบหน้า",
                video_url="https://www.youtube.com/watch?v=5qap5aO4i9A",
                embed_url="https://www.youtube.com/embed/5qap5aO4i9A",
                description="คอร์สสอนเทคนิคการใช้แผ่นกัวซาหินธรรมชาติขูดกระตุ้นคอลลาเจน ยกกระชับกรอบหน้า ลดถุงใต้ตา และขับน้ำเหลืองเสียอย่างถูกต้อง",
                instructor="อ.กัวซา เฮ้าส์",
                duration="12:45 นาที"
            )
            v2 = VideoCourse(
                title="ขั้นตอนการใช้น้ำมันมะพร้าวสกัดเย็นบริสุทธิ์ร่วมกับหินกัวซา",
                category="เทคนิคการใช้ผลิตภัณฑ์",
                video_url="https://www.youtube.com/watch?v=5qap5aO4i9A",
                embed_url="https://www.youtube.com/embed/5qap5aO4i9A",
                description="แนะนำวิธีการใช้น้ำมันมะพร้าวสกัดเย็น 100% ควบคู่กับการนวดหินกัวซาพิงค์ควอตซ์ เพื่อลดการเสียดสี บำรุงผิวล้ำลึก และป้องกันผิวช้ำ",
                instructor="ผู้เชี่ยวชาญกัวซา",
                duration="08:30 นาที"
            )
            v3 = VideoCourse(
                title="เทคนิคนวดขูดกัวซาแผ่นหลังเพื่อรีดสารพิษและคลายกล้ามเนื้อ",
                category="กัวซาร่างกาย",
                video_url="https://www.youtube.com/watch?v=5qap5aO4i9A",
                embed_url="https://www.youtube.com/embed/5qap5aO4i9A",
                description="สอนทักษะการลงน้ำหนัก การสไลด์แผ่นกัวซาตามแนวเส้นลมปราณแผ่นหลัง เพื่อระบายพิษสะสม และลดอาการออฟฟิศซินโดรม",
                instructor="อ.กัวซา เฮ้าส์",
                duration="18:20 นาที"
            )
            db.add_all([v1, v2, v3])
            db.commit()
            print("Database seeded with default video courses")
            
    except Exception as e:
        db.rollback()
        print(f"Error seeding database: {e}")
    finally:
        db.close()


from sqlalchemy import inspect

_migration_done = False

def migrate_database():
    global _migration_done
    if _migration_done:
        return
    db = SessionLocal()
    try:
        inspector = inspect(engine)
        if inspector.has_table("documents"):
            doc_cols = [c['name'] for c in inspector.get_columns("documents")]
            for col in ["received_by", "received_date", "shipping_name", "shipping_address", "payment_slip"]:
                if col not in doc_cols:
                    db.execute(text(f"ALTER TABLE documents ADD COLUMN {col} VARCHAR"))
        
        if inspector.has_table("products"):
            prod_cols = [c['name'] for c in inspector.get_columns("products")]
            if "stock_quantity" not in prod_cols:
                db.execute(text("ALTER TABLE products ADD COLUMN stock_quantity INTEGER DEFAULT 0"))
            if "is_service" not in prod_cols:
                db.execute(text("ALTER TABLE products ADD COLUMN is_service BOOLEAN DEFAULT 0"))
            if "image_url" not in prod_cols:
                db.execute(text("ALTER TABLE products ADD COLUMN image_url VARCHAR"))

        if inspector.has_table("branches"):
            branch_cols = [c['name'] for c in inspector.get_columns("branches")]
            if "image_url" not in branch_cols:
                db.execute(text("ALTER TABLE branches ADD COLUMN image_url VARCHAR"))
            
        db.commit()
        _migration_done = True
    except Exception as e:
        db.rollback()
        print(f"Database migration notice: {e}")
    finally:
        db.close()

migrate_database()
seed_database()

# Authentication Helpers
def get_current_user(access_token: Optional[str] = Cookie(None), db: Session = Depends(get_db)) -> User:
    if not access_token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="กรุณาเข้าสู่ระบบก่อนทำรายการ",
            headers={"WWW-Authenticate": "Bearer"},
        )
    try:
        payload = jwt.decode(access_token, SECRET_KEY, algorithms=[ALGORITHM])
        username: str = payload.get("sub")
        token_version: int = payload.get("token_version", 1)
        if username is None:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="ข้อมูลสิทธิ์การเข้าใช้งานไม่ถูกต้อง")
    except jwt.PyJWTError:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Session หมดอายุ กรุณาเข้าสู่ระบบใหม่")
    
    user = db.query(User).filter(User.username == username).first()
    if user is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="ไม่พบบัญชีผู้ใช้งานในระบบ")
        
    # Session Invalidation Check: Validate token version against DB
    user_token_ver = getattr(user, "token_version", 1)
    if user_token_ver != token_version:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Session ถูกยกเลิกเนื่องจากมีการเปลี่ยนรหัสผ่านหรือออกจากระบบ กรุณาเข้าสู่ระบบใหม่"
        )
        
    return user

def get_current_admin(current_user: User = Depends(get_current_user)) -> User:
    if current_user.role not in ["admin", "developer"]:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="เฉพาะผู้ดูแลระบบ (Admin) หรือ Developer เท่านั้นที่มีสิทธิ์ดำเนินการในส่วนนี้"
        )
    return current_user

def get_current_user_from_cookie(access_token: Optional[str] = Cookie(None), db: Session = Depends(get_db)) -> Optional[User]:
    if not access_token:
        return None
    try:
        payload = jwt.decode(access_token, SECRET_KEY, algorithms=[ALGORITHM])
        username: str = payload.get("sub")
        token_version: int = payload.get("token_version", 1)
        if not username:
            return None
        user = db.query(User).filter(User.username == username).first()
        if user and getattr(user, "token_version", 1) == token_version:
            return user
        return None
    except jwt.PyJWTError:
        return None

# UI Routing endpoints
@app.api_route("/", methods=["GET", "HEAD"], response_class=HTMLResponse)
def get_home_page(request: Request):
    return templates.TemplateResponse(request=request, name="home.html")

@app.get("/admin", response_class=HTMLResponse)
def get_admin_page(request: Request, access_token: Optional[str] = Cookie(None), db: Session = Depends(get_db)):
    user = get_current_user_from_cookie(access_token, db)
    if not user:
        return RedirectResponse(url="/login", status_code=status.HTTP_303_SEE_OTHER)
    return templates.TemplateResponse(request=request, name="index.html", context={"user": user})

@app.get("/login", response_class=HTMLResponse)
def get_login_page(request: Request, access_token: Optional[str] = Cookie(None), db: Session = Depends(get_db)):
    user = get_current_user_from_cookie(access_token, db)
    if user:
        return RedirectResponse(url="/admin", status_code=status.HTTP_303_SEE_OTHER)
    return templates.TemplateResponse(request=request, name="login.html")

@app.post("/api/auth/login")
def login_api(request: Request, username: str = Form(...), password: str = Form(...), db: Session = Depends(get_db)):
    client_ip = "127.0.0.1"
    forwarded = request.headers.get("X-Forwarded-For")
    if forwarded:
        client_ip = forwarded.split(",")[0].strip()
    elif request.headers.get("X-Real-IP"):
        client_ip = request.headers.get("X-Real-IP").strip()
    elif request.client:
        client_ip = request.client.host
        
    # 1. Check Rate Limit / Brute Force
    check_login_rate_limit(client_ip, username)
    
    # 2. Verify User and Password Hash (bcrypt)
    user = db.query(User).filter(User.username == username.strip()).first()
    if not user or not verify_password(password, user.hashed_password):
        record_failed_login(client_ip, username)
        create_audit_log(
            db=db,
            action="LOGIN_FAILED",
            target_type="auth",
            target_id=username.strip(),
            result="failed",
            details=json.dumps({"reason": "Invalid credentials", "attempted_username": username.strip()}),
            username=username.strip(),
            request=request
        )
        return JSONResponse(
            status_code=status.HTTP_401_UNAUTHORIZED,
            content={"success": False, "message": "ชื่อผู้ใช้หรือรหัสผ่านไม่ถูกต้อง"}
        )
    
    # 3. Successful Login
    reset_failed_login(client_ip, username)
    user_token_ver = getattr(user, "token_version", 1)
    token_data = {
        "sub": user.username,
        "token_version": user_token_ver,
        "role": user.role,
        "exp": datetime.datetime.utcnow() + datetime.timedelta(days=7)
    }
    token = jwt.encode(token_data, SECRET_KEY, algorithm=ALGORITHM)
    
    create_audit_log(
        db=db,
        action="LOGIN",
        target_type="auth",
        target_id=str(user.id),
        result="success",
        details=json.dumps({"role": user.role, "fullname": user.fullname}),
        user=user,
        request=request
    )
    
    response = JSONResponse(content={"success": True, "message": "เข้าสู่ระบบสำเร็จ"})
    response.set_cookie(
        key="access_token", 
        value=token, 
        httponly=True, 
        max_age=7 * 24 * 3600, 
        samesite="lax",
        secure=False
    )
    return response

@app.get("/api/auth/logout")
def logout_api(request: Request, access_token: Optional[str] = Cookie(None), db: Session = Depends(get_db)):
    user = get_current_user_from_cookie(access_token, db)
    if user:
        create_audit_log(
            db=db,
            action="LOGOUT",
            target_type="auth",
            target_id=str(user.id),
            result="success",
            user=user,
            request=request
        )
    response = RedirectResponse(url="/login", status_code=status.HTTP_303_SEE_OTHER)
    response.delete_cookie(key="access_token")
    return response

@app.get("/api/auth/me")
def get_me(current_user: User = Depends(get_current_user)):
    return {
        "id": current_user.id,
        "username": current_user.username,
        "fullname": current_user.fullname,
        "role": current_user.role,
        "signature_url": current_user.signature_url or ""
    }

class ChangePasswordSchema(BaseModel):
    old_password: str
    new_password: str

@app.post("/api/auth/change-password")
def change_password_api(
    data: ChangePasswordSchema,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    if not verify_password(data.old_password, current_user.hashed_password):
        create_audit_log(
            db=db,
            action="CHANGE_PASSWORD",
            target_type="user",
            target_id=str(current_user.id),
            result="failed",
            details=json.dumps({"reason": "Incorrect old password"}),
            user=current_user,
            request=request
        )
        raise HTTPException(status_code=400, detail="รหัสผ่านเดิมไม่ถูกต้อง")
        
    if len(data.new_password.strip()) < 4:
        raise HTTPException(status_code=400, detail="รหัสผ่านใหม่ต้องมีความยาวอย่างน้อย 4 ตัวอักษร")
        
    # Securely hash new password with bcrypt
    current_user.hashed_password = hash_password(data.new_password.strip())
    # Session Invalidation: increment token version to invalidate all other active tokens
    current_user.token_version = getattr(current_user, "token_version", 1) + 1
    db.commit()
    
    create_audit_log(
        db=db,
        action="CHANGE_PASSWORD",
        target_type="user",
        target_id=str(current_user.id),
        result="success",
        details=json.dumps({"info": "Password changed successfully; other sessions invalidated"}),
        user=current_user,
        request=request
    )
    
    # Issue fresh token for current user
    token_data = {
        "sub": current_user.username,
        "token_version": current_user.token_version,
        "role": current_user.role,
        "exp": datetime.datetime.utcnow() + datetime.timedelta(days=7)
    }
    new_token = jwt.encode(token_data, SECRET_KEY, algorithm=ALGORITHM)
    
    response = JSONResponse(content={"success": True, "message": "เปลี่ยนรหัสผ่านสำเร็จ และยกเลิก Session เก่าทั้งหมดแล้ว"})
    response.set_cookie(
        key="access_token",
        value=new_token,
        httponly=True,
        max_age=7 * 24 * 3600,
        samesite="lax",
        secure=False
    )
    return response

class ChangeUsernameSchema(BaseModel):
    new_username: str

@app.post("/api/auth/change-username")
def change_username_api(
    data: ChangeUsernameSchema,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    clean_username = data.new_username.strip()
    if not clean_username or len(clean_username) < 3:
        raise HTTPException(status_code=400, detail="ชื่อผู้ใช้งานต้องมีความยาวอย่างน้อย 3 ตัวอักษร")
        
    if clean_username != current_user.username:
        existing = db.query(User).filter(User.username == clean_username).first()
        if existing:
            raise HTTPException(status_code=400, detail="ชื่อผู้ใช้งาน (Username) นี้ถูกใช้งานแล้ว")
            
        old_username = current_user.username
        current_user.username = clean_username
        current_user.token_version = getattr(current_user, "token_version", 1) + 1
        db.commit()
        
        create_audit_log(
            db=db,
            action="CHANGE_USERNAME",
            target_type="user",
            target_id=str(current_user.id),
            result="success",
            details=json.dumps({"old_username": old_username, "new_username": clean_username}),
            user=current_user,
            request=request
        )
        
        token_data = {
            "sub": current_user.username,
            "token_version": current_user.token_version,
            "role": current_user.role,
            "exp": datetime.datetime.utcnow() + datetime.timedelta(days=7)
        }
        new_token = jwt.encode(token_data, SECRET_KEY, algorithm=ALGORITHM)
        
        response = JSONResponse(content={"success": True, "message": "เปลี่ยนชื่อผู้ใช้งานสำเร็จ"})
        response.set_cookie(
            key="access_token",
            value=new_token,
            httponly=True,
            max_age=7 * 24 * 3600,
            samesite="lax",
            secure=False
        )
        return response
        
    return {"success": True, "message": "ชื่อผู้ใช้งานตรงกับปัจจุบัน"}

@app.get("/api/audit-logs")
def get_audit_logs(
    limit: int = 100,
    offset: int = 0,
    action: Optional[str] = None,
    username: Optional[str] = None,
    target_type: Optional[str] = None,
    current_user: User = Depends(get_current_admin),
    db: Session = Depends(get_db)
):
    query = db.query(AuditLog)
    if action and action.strip():
        query = query.filter(AuditLog.action == action.strip().upper())
    if username and username.strip():
        query = query.filter(AuditLog.username.ilike(f"%{username.strip()}%"))
    if target_type and target_type.strip():
        query = query.filter(AuditLog.target_type == target_type.strip().lower())
        
    total = query.count()
    logs = query.order_by(AuditLog.id.desc()).offset(offset).limit(min(limit, 500)).all()
    
    return {
        "total": total,
        "items": [
            {
                "id": l.id,
                "timestamp": l.timestamp.strftime("%Y-%m-%d %H:%M:%S") if l.timestamp else "",
                "user_id": l.user_id,
                "username": l.username,
                "role": l.role,
                "action": l.action,
                "target_type": l.target_type,
                "target_id": l.target_id,
                "ip_address": l.ip_address,
                "user_agent": l.user_agent,
                "result": l.result,
                "details": l.details
            }
            for l in logs
        ]
    }

# ----------------- USER MANAGEMENT API (Admin Only) -----------------
class UserCreateSchema(BaseModel):
    username: str
    fullname: str
    password: str
    role: Optional[str] = "staff"
    signature_url: Optional[str] = ""

class UserUpdateSchema(BaseModel):
    username: str
    fullname: str
    password: Optional[str] = ""
    role: Optional[str] = "staff"
    signature_url: Optional[str] = ""

class UserSignatureUpdateSchema(BaseModel):
    signature_url: Optional[str] = ""

@app.post("/api/users/upload-signature")
def upload_user_signature(file: UploadFile = File(...), current_user: User = Depends(get_current_user)):
    ext = os.path.splitext(file.filename or "")[1].lower()
    if ext not in [".jpg", ".jpeg", ".png", ".webp"]:
        raise HTTPException(status_code=400, detail="รูปแบบไฟล์ไม่รองรับ (รองรับเฉพาะ PNG, JPG, WEBP)")
    try:
        data_url = process_uploaded_image(file, max_dimension=800, quality=90)
        return {"success": True, "url": data_url}
    except Exception as err:
        raise HTTPException(status_code=500, detail=f"เกิดข้อผิดพลาดในการประมวลผลรูปลายเซ็น: {err}")

@app.post("/api/users/me/signature")
def update_my_signature(data: UserSignatureUpdateSchema, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    current_user.signature_url = data.signature_url.strip() if data.signature_url else None
    db.commit()
    return {"success": True, "message": "บันทึกลายเซ็นของคุณเรียบร้อยแล้ว", "signature_url": current_user.signature_url or ""}

@app.get("/api/users")
def list_users(db: Session = Depends(get_db), current_user: User = Depends(get_current_admin)):
    users = db.query(User).order_by(User.id.asc()).all()
    return [
        {
            "id": u.id,
            "username": u.username,
            "fullname": u.fullname,
            "role": u.role or "staff",
            "signature_url": u.signature_url or "",
            "created_at": u.created_at.strftime("%Y-%m-%d %H:%M:%S") if u.created_at else ""
        }
        for u in users
    ]

@app.post("/api/users")
def create_user(user: UserCreateSchema, request: Request, db: Session = Depends(get_db), current_user: User = Depends(get_current_admin)):
    if not user.username or not user.password or not user.fullname:
        raise HTTPException(status_code=400, detail="กรุณากรอกข้อมูลให้ครบถ้วน")
        
    existing = db.query(User).filter(User.username == user.username.strip()).first()
    if existing:
        raise HTTPException(status_code=400, detail="ชื่อผู้ใช้งาน (Username) นี้ถูกใช้งานแล้ว")
        
    role_val = user.role if user.role in ["admin", "developer", "staff"] else "staff"
    new_user = User(
        username=user.username.strip(),
        fullname=user.fullname.strip(),
        hashed_password=hash_password(user.password),
        role=role_val,
        signature_url=user.signature_url.strip() if user.signature_url else None,
        token_version=1
    )
    db.add(new_user)
    db.commit()
    db.refresh(new_user)
    
    create_audit_log(
        db=db,
        action="CREATE_USER",
        target_type="user",
        target_id=str(new_user.id),
        result="success",
        details=json.dumps({"username": new_user.username, "fullname": new_user.fullname, "role": new_user.role}),
        user=current_user,
        request=request
    )
    
    return {"success": True, "message": "เพิ่มผู้ใช้งานสำเร็จ", "id": new_user.id}

@app.put("/api/users/{user_id}")
def update_user(user_id: int, user: UserUpdateSchema, request: Request, db: Session = Depends(get_db), current_user: User = Depends(get_current_admin)):
    u = db.query(User).filter(User.id == user_id).first()
    if not u:
        raise HTTPException(status_code=404, detail="ไม่พบข้อมูลผู้ใช้งาน")
        
    if user.username.strip() != u.username:
        existing = db.query(User).filter(User.username == user.username.strip()).first()
        if existing:
            raise HTTPException(status_code=400, detail="ชื่อผู้ใช้งาน (Username) นี้ถูกใช้งานแล้ว")
            
    old_role = u.role
    old_username = u.username
    u.username = user.username.strip()
    u.fullname = user.fullname.strip()
    if user.role in ["admin", "developer", "staff"]:
        u.role = user.role
    if user.signature_url is not None:
        u.signature_url = user.signature_url.strip() if user.signature_url else None
    
    password_changed = False
    if user.password and user.password.strip():
        if len(user.password.strip()) < 4:
            raise HTTPException(status_code=400, detail="รหัสผ่านต้องมีความยาวอย่างน้อย 4 ตัวอักษร")
        u.hashed_password = hash_password(user.password.strip())
        u.token_version = getattr(u, "token_version", 1) + 1
        password_changed = True
        
    db.commit()
    
    audit_action = "UPDATE_USER"
    if old_role != u.role:
        audit_action = "ROLE_CHANGE"
        
    create_audit_log(
        db=db,
        action=audit_action,
        target_type="user",
        target_id=str(u.id),
        result="success",
        details=json.dumps({
            "old_username": old_username,
            "new_username": u.username,
            "old_role": old_role,
            "new_role": u.role,
            "password_changed": password_changed
        }),
        user=current_user,
        request=request
    )
    
    return {"success": True, "message": "แก้ไขข้อมูลผู้ใช้งานสำเร็จ"}

@app.delete("/api/users/{user_id}")
def delete_user(user_id: int, request: Request, db: Session = Depends(get_db), current_user: User = Depends(get_current_admin)):
    if current_user.id == user_id:
        raise HTTPException(status_code=400, detail="ไม่สามารถลบบัญชีผู้ใช้ที่กำลังเข้าสู่ระบบอยู่ได้")
        
    u = db.query(User).filter(User.id == user_id).first()
    if not u:
        raise HTTPException(status_code=404, detail="ไม่พบข้อมูลผู้ใช้งาน")
        
    # Check if user has created documents (protect data integrity)
    has_docs = db.query(Document).filter(Document.created_by_user_id == user_id).count() > 0
    if has_docs:
        raise HTTPException(
            status_code=400,
            detail="ไม่สามารถลบผู้ใช้งานนี้ได้ เนื่องจากมีประวัติการสร้างเอกสารในระบบ"
        )
        
    deleted_username = u.username
    deleted_role = u.role
    try:
        db.delete(u)
        db.commit()
        
        create_audit_log(
            db=db,
            action="DELETE_USER",
            target_type="user",
            target_id=str(user_id),
            result="success",
            details=json.dumps({"deleted_username": deleted_username, "deleted_role": deleted_role}),
            user=current_user,
            request=request
        )
        
        return {"success": True, "message": "ลบผู้ใช้งานสำเร็จ"}
    except Exception as e:
        db.rollback()
        print(f"Error deleting user: {e}")
        raise HTTPException(status_code=500, detail="เกิดข้อผิดพลาดในการลบผู้ใช้งาน กรุณาลองใหม่อีกครั้ง")

# ----------------- CUSTOMER API -----------------
class CustomerSchema(BaseModel):
    name: str
    address: str
    tax_id: str
    phone: Optional[str] = ""
    email: Optional[str] = ""
    notes: Optional[str] = ""

@app.get("/api/customers")
def list_customers(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    return db.query(Customer).order_by(Customer.name.asc()).all()

@app.post("/api/customers")
def create_customer(customer: CustomerSchema, request: Request, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    # Check if duplicate name
    existing = db.query(Customer).filter(Customer.name == customer.name.strip()).first()
    if existing:
        raise HTTPException(status_code=400, detail="มีลูกค้าชื่อนี้อยู่ในระบบแล้ว")
    
    new_cust = Customer(
        name=customer.name.strip(),
        address=customer.address.strip(),
        tax_id=customer.tax_id.strip(),
        phone=customer.phone,
        email=customer.email,
        notes=customer.notes
    )
    db.add(new_cust)
    db.commit()
    db.refresh(new_cust)
    
    create_audit_log(
        db=db,
        action="CREATE_CUSTOMER",
        target_type="customer",
        target_id=str(new_cust.id),
        result="success",
        details=json.dumps({"name": new_cust.name, "tax_id": new_cust.tax_id}),
        user=current_user,
        request=request
    )
    
    return new_cust

@app.put("/api/customers/{customer_id}")
def update_customer(customer_id: int, customer: CustomerSchema, request: Request, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    cust = db.query(Customer).filter(Customer.id == customer_id).first()
    if not cust:
        raise HTTPException(status_code=404, detail="ไม่พบข้อมูลลูกค้า")
        
    cust.name = customer.name.strip()
    cust.address = customer.address.strip()
    cust.tax_id = customer.tax_id.strip()
    cust.phone = customer.phone
    cust.email = customer.email
    cust.notes = customer.notes
    db.commit()
    db.refresh(cust)
    
    create_audit_log(
        db=db,
        action="UPDATE_CUSTOMER",
        target_type="customer",
        target_id=str(cust.id),
        result="success",
        details=json.dumps({"name": cust.name, "tax_id": cust.tax_id}),
        user=current_user,
        request=request
    )
    
    return cust

@app.delete("/api/customers/{customer_id}")
def delete_customer(customer_id: int, request: Request, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    cust = db.query(Customer).filter(Customer.id == customer_id).first()
    if not cust:
        raise HTTPException(status_code=404, detail="ไม่พบข้อมูลลูกค้า")
        
    # Check if customer has documents (protect data integrity)
    has_docs = db.query(Document).filter(Document.customer_id == customer_id).count() > 0
    if has_docs:
        raise HTTPException(
            status_code=400,
            detail="ไม่สามารถลบลูกค้ารายนี้ได้ เนื่องจากมีประวัติเอกสารในระบบ"
        )
        
    deleted_name = cust.name
    try:
        db.delete(cust)
        db.commit()
        
        create_audit_log(
            db=db,
            action="DELETE_CUSTOMER",
            target_type="customer",
            target_id=str(customer_id),
            result="success",
            details=json.dumps({"deleted_name": deleted_name}),
            user=current_user,
            request=request
        )
        
        return {"success": True, "message": "ลบข้อมูลลูกค้าสำเร็จ"}
    except Exception as e:
        db.rollback()
        print(f"Error deleting customer: {e}")
        raise HTTPException(status_code=500, detail="เกิดข้อผิดพลาดในการลบข้อมูลลูกค้า")

# ----------------- VENDORS / SUPPLIERS API -----------------
class VendorSchema(BaseModel):
    name: str
    address: Optional[str] = ""
    tax_id: Optional[str] = ""
    phone: Optional[str] = ""
    email: Optional[str] = ""
    default_category: Optional[str] = ""
    notes: Optional[str] = ""

@app.get("/api/vendors")
def list_vendors(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    return db.query(Vendor).order_by(Vendor.name.asc()).all()

@app.post("/api/vendors")
def create_vendor(vendor: VendorSchema, request: Request, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    clean_name = (vendor.name or "").strip()
    if not clean_name:
        raise HTTPException(status_code=400, detail="กรุณาระบุชื่อร้านค้า / เจ้าหนี้")
    existing = db.query(Vendor).filter(Vendor.name == clean_name).first()
    if existing:
        raise HTTPException(status_code=400, detail="มีร้านค้า / เจ้าหนี้ชื่อนี้อยู่ในระบบแล้ว")

    new_vendor = Vendor(
        name=clean_name,
        address=(vendor.address or "").strip(),
        tax_id=(vendor.tax_id or "").strip(),
        phone=(vendor.phone or "").strip(),
        email=(vendor.email or "").strip(),
        default_category=(vendor.default_category or "").strip(),
        notes=(vendor.notes or "").strip()
    )
    db.add(new_vendor)
    db.commit()
    db.refresh(new_vendor)

    create_audit_log(
        db=db,
        action="CREATE_VENDOR",
        target_type="vendor",
        target_id=str(new_vendor.id),
        result="success",
        details=json.dumps({"name": new_vendor.name, "tax_id": new_vendor.tax_id}),
        user=current_user,
        request=request
    )
    return new_vendor

@app.put("/api/vendors/{vendor_id}")
def update_vendor(vendor_id: int, vendor: VendorSchema, request: Request, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    v = db.query(Vendor).filter(Vendor.id == vendor_id).first()
    if not v:
        raise HTTPException(status_code=404, detail="ไม่พบข้อมูลร้านค้า / เจ้าหนี้")

    clean_name = (vendor.name or "").strip()
    if not clean_name:
        raise HTTPException(status_code=400, detail="กรุณาระบุชื่อร้านค้า / เจ้าหนี้")
    dup = db.query(Vendor).filter(Vendor.name == clean_name, Vendor.id != vendor_id).first()
    if dup:
        raise HTTPException(status_code=400, detail="มีร้านค้า / เจ้าหนี้ชื่อนี้อยู่ในระบบแล้ว")

    v.name = clean_name
    v.address = (vendor.address or "").strip()
    v.tax_id = (vendor.tax_id or "").strip()
    v.phone = (vendor.phone or "").strip()
    v.email = (vendor.email or "").strip()
    v.default_category = (vendor.default_category or "").strip()
    v.notes = (vendor.notes or "").strip()
    db.commit()
    db.refresh(v)

    create_audit_log(
        db=db,
        action="UPDATE_VENDOR",
        target_type="vendor",
        target_id=str(v.id),
        result="success",
        details=json.dumps({"name": v.name}),
        user=current_user,
        request=request
    )
    return v

@app.delete("/api/vendors/{vendor_id}")
def delete_vendor(vendor_id: int, request: Request, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    v = db.query(Vendor).filter(Vendor.id == vendor_id).first()
    if not v:
        raise HTTPException(status_code=404, detail="ไม่พบข้อมูลร้านค้า / เจ้าหนี้")

    deleted_name = v.name
    try:
        db.delete(v)
        db.commit()
        create_audit_log(
            db=db,
            action="DELETE_VENDOR",
            target_type="vendor",
            target_id=str(vendor_id),
            result="success",
            details=json.dumps({"deleted_name": deleted_name}),
            user=current_user,
            request=request
        )
        return {"success": True, "message": "ลบข้อมูลร้านค้า / เจ้าหนี้สำเร็จ"}
    except Exception as e:
        db.rollback()
        print(f"Error deleting vendor: {e}")
        raise HTTPException(status_code=500, detail="เกิดข้อผิดพลาดในการลบข้อมูลร้านค้า / เจ้าหนี้")

# ----------------- PRODUCT API -----------------
class ProductSchema(BaseModel):
    code: Optional[str] = ""
    name: str
    description: Optional[str] = ""
    unit_price: float
    stock_quantity: Optional[int] = 0
    is_service: Optional[bool] = False
    image_url: Optional[str] = ""

@app.get("/api/products")
def list_products(db: Session = Depends(get_db)):
    return db.query(Product).order_by(Product.code.asc()).all()

@app.post("/api/products")
def create_product(product: ProductSchema, request: Request, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    if product.code:
        existing = db.query(Product).filter(Product.code == product.code).first()
        if existing:
            raise HTTPException(status_code=404, detail="รหัสสินค้านี้ซ้ำในระบบ")
            
    new_prod = Product(
        code=product.code or None,
        name=product.name,
        description=product.description,
        unit_price=product.unit_price,
        stock_quantity=product.stock_quantity or 0,
        is_service=product.is_service or False,
        image_url=product.image_url
    )
    db.add(new_prod)
    db.commit()
    db.refresh(new_prod)
    
    create_audit_log(
        db=db,
        action="CREATE_PRODUCT",
        target_type="product",
        target_id=str(new_prod.id),
        result="success",
        details=json.dumps({"name": new_prod.name, "code": new_prod.code, "unit_price": new_prod.unit_price}),
        user=current_user,
        request=request
    )
    
    return new_prod

@app.put("/api/products/{product_id}")
def update_product(product_id: int, product: ProductSchema, request: Request, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    prod = db.query(Product).filter(Product.id == product_id).first()
    if not prod:
        raise HTTPException(status_code=404, detail="ไม่พบข้อมูลสินค้า")
        
    if product.code and product.code != prod.code:
        existing = db.query(Product).filter(Product.code == product.code).first()
        if existing:
            raise HTTPException(status_code=404, detail="รหัสสินค้านี้ซ้ำในระบบ")
            
    prod.code = product.code or None
    prod.name = product.name
    prod.description = product.description
    prod.unit_price = product.unit_price
    prod.stock_quantity = product.stock_quantity or 0
    prod.is_service = product.is_service or False
    prod.image_url = product.image_url
    db.commit()
    db.refresh(prod)
    
    create_audit_log(
        db=db,
        action="UPDATE_PRODUCT",
        target_type="product",
        target_id=str(prod.id),
        result="success",
        details=json.dumps({"name": prod.name, "code": prod.code, "unit_price": prod.unit_price}),
        user=current_user,
        request=request
    )
    
    return prod

@app.delete("/api/products/{product_id}")
def delete_product(product_id: int, request: Request, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    prod = db.query(Product).filter(Product.id == product_id).first()
    if not prod:
        raise HTTPException(status_code=404, detail="ไม่พบข้อมูลสินค้า")
    deleted_name = prod.name
    db.delete(prod)
    db.commit()
    
    create_audit_log(
        db=db,
        action="DELETE_PRODUCT",
        target_type="product",
        target_id=str(product_id),
        result="success",
        details=json.dumps({"deleted_name": deleted_name}),
        user=current_user,
        request=request
    )
    
    return {"success": True, "message": "ลบข้อมูลสินค้าสำเร็จ"}

# ----------------- DOCUMENT API -----------------
class DocumentItemSchema(BaseModel):
    description: str
    quantity: float
    unit_price: float

class DocumentCreateSchema(BaseModel):
    date: str
    customer_id: Optional[int] = None
    customer_name: str
    customer_address: str
    customer_tax_id: str
    customer_phone: Optional[str] = ""
    customer_email: Optional[str] = ""
    payment_method: str # CASH / TRANSFER / CHEQUE
    cheque_bank: Optional[str] = ""
    cheque_number: Optional[str] = ""
    cheque_date: Optional[str] = ""
    cheque_branch: Optional[str] = ""
    received_by: Optional[str] = ""
    received_date: Optional[str] = ""
    shipping_name: Optional[str] = ""
    shipping_address: Optional[str] = ""
    payment_slip: Optional[str] = ""
    signature_url: Optional[str] = ""
    total_amount_before_vat: float
    vat_amount: float
    total_amount_after_vat: float
    items: List[DocumentItemSchema]

def resequence_documents(db: Session, year: Optional[str] = None):
    """
    Resequence invoice numbers strictly chronologically by date in monthly format:
    HS-YYYY-MMSS (e.g. Month 08: HS-2026-0801, HS-2026-0802... Month 11: HS-2026-1101...).
    Sort order within month: date ASC, created_at ASC, id ASC.
    - If a document is entered with a past/retroactive date, it automatically slots in,
      and subsequent documents in that month shift up.
    - If a document is deleted, the remaining documents in that month re-sequence continuously
      without gaps.
    """
    import uuid
    from collections import defaultdict
    from sqlalchemy import func, or_
    years_query = db.query(func.substr(Document.date, 1, 4)).distinct().all()
    target_years = sorted(list({y[0] for y in years_query if y[0] and len(y[0]) == 4 and y[0].isdigit()}))
    if not target_years:
        target_years = [str(datetime.date.today().year)]
    if year:
        target_years = sorted(list(set(target_years + [str(year)])))

    for yr in target_years:
        docs = db.query(Document).filter(
            or_(
                Document.date.like(f"{yr}-%"),
                Document.document_number.like(f"HS-{yr}-%"),
                Document.document_number.like(f"INV-{yr}-%"),
                Document.document_number.like(f"TEMP-{yr}-%")
            )
        ).all()
        if not docs:
            continue

        # Group by month
        month_groups = defaultdict(list)
        for d in docs:
            d_date = (d.date or "").strip().split('T')[0]
            parts = d_date.split('-')
            m_str = f"{int(parts[1]):02d}" if len(parts) >= 2 and parts[1].isdigit() else "01"
            month_groups[m_str].append(d)

        # Pass 1: Give temporary unique numbers to avoid unique constraint violations
        for d in docs:
            d.document_number = f"TEMP-{yr}-{d.id}-{uuid.uuid4().hex[:6]}"
        db.flush()

        # Pass 2: Assign continuous chronological sequence per month: HS-YYYY-MM01, HS-YYYY-MM02, ...
        for m_str in sorted(month_groups.keys()):
            m_docs = month_groups[m_str]
            def sort_key(d):
                d_date = (d.date or "9999-99-99").strip().split('T')[0]
                d_created = d.created_at.isoformat() if d.created_at else d_date
                return (d_date, d_created, d.id or 0)

            sorted_m_docs = sorted(m_docs, key=sort_key)
            for seq, d in enumerate(sorted_m_docs, start=1):
                d.document_number = f"HS-{yr}-{m_str}{seq:02d}"
            db.flush()

def resequence_expenses(db: Session, year: Optional[str] = None):
    """
    Resequence payment voucher numbers strictly chronologically by date in monthly format:
    PV-YYYY-MMSS (e.g. Month 08: PV-2026-0801, Month 09: PV-2026-0901, Month 11: PV-2026-1101...).
    Sort order within month: date ASC, created_at ASC, id ASC.
    - If an expense is entered with a past/retroactive date, it automatically slots in,
      and subsequent expenses in that month shift up.
    - If an expense is deleted, the remaining expenses in that month re-sequence continuously
      without gaps.
    """
    import uuid
    from collections import defaultdict
    from database import Expense
    from sqlalchemy import func, or_
    years_query = db.query(func.substr(Expense.date, 1, 4)).distinct().all()
    target_years = sorted(list({y[0] for y in years_query if y[0] and len(y[0]) == 4 and y[0].isdigit()}))
    if not target_years:
        target_years = [str(datetime.date.today().year)]
    if year:
        target_years = sorted(list(set(target_years + [str(year)])))

    for yr in target_years:
        exps = db.query(Expense).filter(
            or_(
                Expense.date.like(f"{yr}-%"),
                Expense.voucher_number.like(f"PV-{yr}-%"),
                Expense.voucher_number.like(f"TEMP-PV-{yr}-%")
            )
        ).all()
        if not exps:
            continue

        # Group by month
        month_groups = defaultdict(list)
        for e in exps:
            e_date = (e.date or "").strip().split('T')[0]
            parts = e_date.split('-')
            m_str = f"{int(parts[1]):02d}" if len(parts) >= 2 and parts[1].isdigit() else "01"
            month_groups[m_str].append(e)

        # Pass 1: Give temporary unique numbers to avoid conflict
        for e in exps:
            e.voucher_number = f"TEMP-PV-{yr}-{e.id}-{uuid.uuid4().hex[:6]}"
        db.flush()

        # Pass 2: Assign continuous chronological sequence per month: PV-YYYY-MM01, PV-YYYY-MM02, ...
        for m_str in sorted(month_groups.keys()):
            m_exps = month_groups[m_str]
            def sort_key(e):
                e_date = (e.date or "9999-99-99").strip().split('T')[0]
                e_created = e.created_at.isoformat() if e.created_at else e_date
                return (e_date, e_created, e.id or 0)

            sorted_m_exps = sorted(m_exps, key=sort_key)
            for seq, e in enumerate(sorted_m_exps, start=1):
                e.voucher_number = f"PV-{yr}-{m_str}{seq:02d}"
            db.flush()

def generate_invoice_number(db: Session, year: str, month: str = "01") -> str:
    m_str = f"{int(month):02d}" if month and month.isdigit() else "01"
    prefix = f"HS-{year}-{m_str}"
    result = db.execute(
        text("SELECT document_number FROM documents WHERE document_number LIKE :prefix ORDER BY document_number DESC LIMIT 1"),
        {"prefix": f"{prefix}%"}
    ).fetchone()
    
    if result:
        last_num = result[0]
        try:
            serial_part = last_num[len(prefix):]
            next_serial = int(serial_part) + 1
        except (ValueError, IndexError):
            next_serial = 1
    else:
        next_serial = 1
        
    return f"HS-{year}-{m_str}{next_serial:02d}"

@app.post("/api/documents")
def create_document(doc_data: DocumentCreateSchema, request: Request, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    # 1. Validation for empty items or missing fields
    if not doc_data.items or len(doc_data.items) == 0:
        raise HTTPException(status_code=400, detail="กรุณาระบุรายการสินค้าอย่างน้อย 1 รายการ")
    
    # 2. Re-calculate all amounts on Backend
    validated_items = []
    subtotal = 0.0
    for idx, item in enumerate(doc_data.items, 1):
        desc = (item.description or "").strip()
        if not desc:
            raise HTTPException(status_code=400, detail=f"กรุณาระบุชื่อรายการสินค้าลำดับที่ {idx}")
        qty = float(item.quantity)
        if qty <= 0:
            raise HTTPException(status_code=400, detail=f"จำนวนสินค้าในรายการลำดับที่ {idx} ต้องมากกว่า 0")
        price = float(item.unit_price)
        if price < 0:
            raise HTTPException(status_code=400, detail=f"ราคาสินค้าในรายการลำดับที่ {idx} ต้องไม่ติดลบ")
        
        item_amt = round(qty * price, 2)
        subtotal += item_amt
        validated_items.append({
            "item_index": idx,
            "description": desc,
            "quantity": qty,
            "unit_price": price,
            "amount": item_amt
        })

    subtotal = round(subtotal, 2)
    vat_amount = 0.0
    total_after_vat = subtotal
    total_text = bahttext(subtotal)

    doc_year = "2026"
    if doc_data.date and len(doc_data.date) >= 4:
        doc_year = doc_data.date[:4]

    import uuid
    try:
        with db.begin_nested():
            placeholder_num = f"TEMP-{doc_year}-{uuid.uuid4().hex}"
            new_doc = Document(
                document_number=placeholder_num,
                date=doc_data.date,
                customer_id=doc_data.customer_id,
                customer_name=doc_data.customer_name.strip(),
                customer_address=doc_data.customer_address.strip(),
                customer_tax_id=doc_data.customer_tax_id.strip(),
                customer_phone=doc_data.customer_phone,
                customer_email=doc_data.customer_email,
                total_amount_before_vat=subtotal,
                vat_amount=vat_amount,
                total_amount_after_vat=total_after_vat,
                total_amount_text=total_text,
                payment_method=doc_data.payment_method,
                cheque_bank=doc_data.cheque_bank if doc_data.payment_method == "CHEQUE" else None,
                cheque_number=doc_data.cheque_number if doc_data.payment_method == "CHEQUE" else None,
                cheque_date=doc_data.cheque_date if doc_data.payment_method == "CHEQUE" else None,
                cheque_branch=doc_data.cheque_branch if doc_data.payment_method == "CHEQUE" else None,
                received_by=doc_data.received_by,
                received_date=doc_data.received_date,
                shipping_name=doc_data.shipping_name,
                shipping_address=doc_data.shipping_address,
                payment_slip=doc_data.payment_slip,
                signature_url=doc_data.signature_url.strip() if (doc_data.signature_url and doc_data.signature_url.strip()) else ((current_user.signature_url or None) if current_user and hasattr(current_user, 'signature_url') else None),
                created_by_user_id=current_user.id if current_user else 1,
                created_by_username=current_user.fullname if current_user else "System",
                status="issued"
            )
            
            db.add(new_doc)
            db.flush()
            
            for v_item in validated_items:
                new_item = DocumentItem(
                    document_id=new_doc.id,
                    item_index=v_item["item_index"],
                    description=v_item["description"],
                    quantity=v_item["quantity"],
                    unit_price=v_item["unit_price"],
                    amount=v_item["amount"]
                )
                db.add(new_item)
                
                prod = db.query(Product).filter(Product.name == v_item["description"]).first()
                if prod and not prod.is_service:
                    prod.stock_quantity = max(0, (prod.stock_quantity or 0) - int(v_item["quantity"]))
            
            db.flush()
            # Resequence documents chronologically so retroactive dates slot in cleanly
            resequence_documents(db, doc_year)

        db.commit()
        db.refresh(new_doc)
        doc_num = new_doc.document_number

        create_audit_log(
            db=db,
            action="CREATE_DOCUMENT",
            target_type="document",
            target_id=doc_num,
            result="success",
            details=json.dumps({"total": total_after_vat, "customer": new_doc.customer_name}),
            user=current_user,
            request=request
        )
        return {"success": True, "document_id": new_doc.id, "document_number": doc_num}
    except Exception as e:
        db.rollback()
        print(f"Error creating document: {e}")
        raise HTTPException(status_code=500, detail="เกิดข้อผิดพลาดในการบันทึกเอกสาร กรุณาลองใหม่อีกครั้ง")

@app.post("/api/documents/resequence")
def resequence_all_documents_endpoint(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    try:
        resequence_documents(db)
        db.commit()
        return {"success": True, "message": "จัดเรียงเลขที่เอกสารตามวันที่และรันเลขต่อเนื่องเรียบร้อยแล้ว"}
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=f"เกิดข้อผิดพลาดในการจัดเรียงเลขที่เอกสาร: {e}")

@app.get("/api/documents")
def list_documents(
    query: Optional[str] = None,
    date: Optional[str] = None,
    month: Optional[str] = None,
    start_month: Optional[str] = None,
    end_month: Optional[str] = None,
    year: Optional[str] = None,
    customer_id: Optional[int] = None,
    payment_method: Optional[str] = None,
    ids: Optional[str] = None,
    sort: Optional[str] = "desc",
    db: Session = Depends(get_db), 
    current_user: User = Depends(get_current_user)
):
    q = db.query(Document).options(joinedload(Document.items))
    
    if ids and ids.strip():
        id_list = [int(x.strip()) for x in ids.split(',') if x.strip().isdigit()]
        if id_list:
            q = q.filter(Document.id.in_(id_list))
            return q.order_by(Document.document_number.asc()).all()
    
    if query:
        search_filter = or_(
            Document.document_number.like(f"%{query}%"),
            Document.customer_name.like(f"%{query}%")
        )
        q = q.filter(search_filter)
        
    if date and date.strip():
        q = q.filter(Document.date == date.strip())
    else:
        s_m = start_month or month
        e_m = end_month or s_m
        if s_m and s_m.strip() and s_m.strip() != "ALL":
            try:
                s_val = int(s_m.strip())
                e_val = int(e_m.strip()) if (e_m and e_m.strip() and e_m.strip() != "ALL") else s_val
                if s_val > e_val:
                    s_val, e_val = e_val, s_val
                allowed_months = [f"{m:02d}" for m in range(s_val, e_val + 1)]
                if year and year.strip() and year.strip() != "ALL":
                    q = q.filter(or_(*[Document.date.like(f"{year.strip()}-{m}-%") for m in allowed_months]))
                else:
                    q = q.filter(or_(*[Document.date.like(f"%-{m}-%") for m in allowed_months]))
            except ValueError:
                pass
        elif year and year.strip() and year.strip() != "ALL":
            q = q.filter(Document.date.like(f"{year.strip()}-%"))
        
    if customer_id:
        q = q.filter(Document.customer_id == customer_id)
        
    if payment_method and payment_method.strip() and payment_method.strip() != "ALL":
        q = q.filter(Document.payment_method == payment_method.strip())
        
    return q.order_by(Document.document_number.desc()).all()

def format_thai_date(date_str: Optional[str]) -> str:
    if not date_str:
        return "-"
    try:
        parts = str(date_str).split("-")
        if len(parts) != 3:
            return str(date_str)
        year = int(parts[0]) + 543
        month_idx = int(parts[1]) - 1
        day = int(parts[2])
        months = ['ม.ค.', 'ก.พ.', 'มี.ค.', 'เม.ย.', 'พ.ค.', 'มิ.ย.', 'ก.ค.', 'ส.ค.', 'ก.ย.', 'ต.ค.', 'พ.ย.', 'ธ.ค.']
        if 0 <= month_idx < 12:
            return f"{day} {months[month_idx]} {year}"
        return f"{day}/{parts[1]}/{year}"
    except Exception:
        return str(date_str)

def generate_single_invoice_excel(doc: Document) -> bytes:
    import openpyxl
    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
    from io import BytesIO

    wb = openpyxl.Workbook()
    ws = wb.active
    doc_number = doc.document_number or "RECEIPT"
    ws.title = f"{doc_number}"[:31]
    ws.views.sheetView[0].showGridLines = True

    FONT_FAMILY = "Tahoma"
    COLOR_PRIMARY = "1A1A1A"
    COLOR_GRAY_TEXT = "555555"
    COLOR_LIGHT_BG = "F7F5F0"
    COLOR_TOTAL_BG = "EFECE6"
    COLOR_BORDER = "D4CFC7"

    font_co_th = Font(name=FONT_FAMILY, size=15, bold=True, color=COLOR_PRIMARY)
    font_co_en = Font(name=FONT_FAMILY, size=9, bold=True, color=COLOR_GRAY_TEXT)
    font_co_detail = Font(name=FONT_FAMILY, size=8.5, color="444444")

    font_title_th = Font(name=FONT_FAMILY, size=16, bold=True, color=COLOR_PRIMARY)
    font_title_en = Font(name=FONT_FAMILY, size=9.5, bold=True, color="777777")
    font_meta_bold = Font(name=FONT_FAMILY, size=10, bold=True, color=COLOR_PRIMARY)
    font_meta = Font(name=FONT_FAMILY, size=9.5, color=COLOR_PRIMARY)

    font_box_header = Font(name=FONT_FAMILY, size=9.5, bold=True, color=COLOR_PRIMARY)
    font_tbl_hdr = Font(name=FONT_FAMILY, size=10, bold=True, color=COLOR_PRIMARY)
    font_cell = Font(name=FONT_FAMILY, size=9.5, color="222222")
    font_cell_bold = Font(name=FONT_FAMILY, size=10, bold=True, color=COLOR_PRIMARY)
    font_cell_italic = Font(name=FONT_FAMILY, size=9, italic=True, color="666666")

    fill_brand_light = PatternFill(start_color=COLOR_LIGHT_BG, end_color=COLOR_LIGHT_BG, fill_type="solid")
    fill_box_header = PatternFill(start_color="F2EFE9", end_color="F2EFE9", fill_type="solid")
    fill_total = PatternFill(start_color=COLOR_TOTAL_BG, end_color=COLOR_TOTAL_BG, fill_type="solid")

    border_thin_all = Border(
        left=Side(style='thin', color=COLOR_BORDER),
        right=Side(style='thin', color=COLOR_BORDER),
        top=Side(style='thin', color=COLOR_BORDER),
        bottom=Side(style='thin', color=COLOR_BORDER)
    )
    border_double_bottom = Border(
        left=Side(style='thin', color=COLOR_BORDER),
        right=Side(style='thin', color=COLOR_BORDER),
        top=Side(style='thin', color=COLOR_BORDER),
        bottom=Side(style='double', color=COLOR_PRIMARY)
    )

    ws.column_dimensions['A'].width = 10
    ws.column_dimensions['B'].width = 42
    ws.column_dimensions['C'].width = 14
    ws.column_dimensions['D'].width = 18
    ws.column_dimensions['E'].width = 20

    ws.row_dimensions[1].height = 22
    ws.row_dimensions[2].height = 16
    ws.row_dimensions[3].height = 15
    ws.row_dimensions[4].height = 15

    # Embed Guasha House logo if exists
    import os
    from openpyxl.drawing.image import Image as XLImage
    logo_path = "static/logo.png"
    if os.path.exists(logo_path):
        try:
            img = XLImage(logo_path)
            img.width = 58
            img.height = 46
            ws.add_image(img, 'A1')
        except Exception:
            pass

    ws.merge_cells('B1:C1'); ws['B1'] = "บริษัท กัวซา เฮ้าส์ จำกัด"; ws['B1'].font = font_co_th
    ws.merge_cells('D1:E1'); ws['D1'] = "ใบเสร็จรับเงิน"; ws['D1'].font = font_title_th; ws['D1'].alignment = Alignment(horizontal='right')

    ws.merge_cells('B2:C2'); ws['B2'] = "GUASHA HOUSE CO., LTD."; ws['B2'].font = font_co_en
    ws.merge_cells('D2:E2'); ws['D2'] = "RECEIPT"; ws['D2'].font = font_title_en; ws['D2'].alignment = Alignment(horizontal='right')

    ws.merge_cells('B3:C3'); ws['B3'] = "199/4 ถนนกรุงเทพกรีฑา แขวงหัวหมาก เขตบางกะปิ กรุงเทพมหานคร 10240"; ws['B3'].font = font_co_detail
    ws.merge_cells('D3:E3'); ws['D3'] = f"เลขที่ / No. : {doc.document_number}"; ws['D3'].font = font_meta_bold; ws['D3'].alignment = Alignment(horizontal='right')

    ws.merge_cells('B4:C4'); ws['B4'] = "โทร. 061-496-6361 | เลขประจำตัวผู้เสียภาษีอากร: 0105565028948"; ws['B4'].font = font_co_detail
    thai_date = format_thai_date(doc.date)
    ws.merge_cells('D4:E4'); ws['D4'] = f"วันที่ / Date : {thai_date}"; ws['D4'].font = font_meta; ws['D4'].alignment = Alignment(horizontal='right')

    ws.merge_cells('A6:E6')
    ws['A6'] = "ข้อมูลลูกค้า / CUSTOMER INFORMATION"
    ws['A6'].font = font_box_header
    ws['A6'].fill = fill_box_header
    for col in ['A', 'B', 'C', 'D', 'E']:
        ws[f'{col}6'].border = border_thin_all

    ws.merge_cells('A7:C7')
    ws['A7'] = f"ชื่อลูกค้า: {doc.customer_name or '-'}"
    ws['A7'].font = font_cell_bold
    ws.merge_cells('D7:E7')
    ws['D7'] = f"เลขประจำตัวผู้เสียภาษี: {doc.customer_tax_id or '-'}"
    ws['D7'].font = font_cell
    for col in ['A', 'B', 'C', 'D', 'E']:
        ws[f'{col}7'].border = border_thin_all

    ws.merge_cells('A8:C8')
    ws['A8'] = f"ที่อยู่: {doc.customer_address or '-'}"
    ws['A8'].font = font_cell
    ws.merge_cells('D8:E8')
    ws['D8'] = f"เบอร์โทรศัพท์: {doc.customer_phone or '-'}"
    ws['D8'].font = font_cell
    for col in ['A', 'B', 'C', 'D', 'E']:
        ws[f'{col}8'].border = border_thin_all

    headers = [
        ('A10', 'ลำดับ\nItem', Alignment(horizontal='center', vertical='center', wrap_text=True)),
        ('B10', 'รายการสินค้า / บริการ\nDescription', Alignment(horizontal='left', vertical='center', wrap_text=True)),
        ('C10', 'จำนวน\nQuantity', Alignment(horizontal='center', vertical='center', wrap_text=True)),
        ('D10', 'ราคาต่อหน่วย\nUnit Price', Alignment(horizontal='right', vertical='center', wrap_text=True)),
        ('E10', 'จำนวนเงิน\nAmount', Alignment(horizontal='right', vertical='center', wrap_text=True)),
    ]
    ws.row_dimensions[10].height = 26
    for cell_id, text_val, align in headers:
        cell = ws[cell_id]
        cell.value = text_val
        cell.font = font_tbl_hdr
        cell.fill = fill_brand_light
        cell.alignment = align
        cell.border = border_thin_all

    items = sorted(doc.items, key=lambda x: x.item_index) if doc.items else []
    curr_row = 11
    for idx, it in enumerate(items, 1):
        ws.row_dimensions[curr_row].height = 22
        
        c_idx = ws[f'A{curr_row}']
        c_idx.value = idx
        c_idx.font = font_cell
        c_idx.alignment = Alignment(horizontal='center', vertical='center')
        c_idx.border = border_thin_all

        c_name = ws[f'B{curr_row}']
        c_name.value = it.description or ""
        c_name.font = font_cell
        c_name.alignment = Alignment(horizontal='left', vertical='center')
        c_name.border = border_thin_all

        c_qty = ws[f'C{curr_row}']
        c_qty.value = int(it.quantity) if it.quantity == int(it.quantity) else it.quantity
        c_qty.font = font_cell
        c_qty.number_format = '#,##0'
        c_qty.alignment = Alignment(horizontal='center', vertical='center')
        c_qty.border = border_thin_all

        c_price = ws[f'D{curr_row}']
        c_price.value = float(it.unit_price or 0)
        c_price.font = font_cell
        c_price.number_format = '฿#,##0.00'
        c_price.alignment = Alignment(horizontal='right', vertical='center')
        c_price.border = border_thin_all

        c_total = ws[f'E{curr_row}']
        c_total.value = float(it.amount or 0)
        c_total.font = font_cell_bold
        c_total.number_format = '฿#,##0.00'
        c_total.alignment = Alignment(horizontal='right', vertical='center')
        c_total.border = border_thin_all

        curr_row += 1

    if len(items) < 5:
        for _ in range(5 - len(items)):
            ws.row_dimensions[curr_row].height = 20
            for col in ['A', 'B', 'C', 'D', 'E']:
                ws[f'{col}{curr_row}'].border = border_thin_all
            curr_row += 1

    total_val = float(doc.total_amount_before_vat or 0)
    total_words = doc.total_amount_text or bahttext(total_val)

    ws.merge_cells(f'A{curr_row}:C{curr_row}')
    ws[f'A{curr_row}'] = f"จำนวนเงินตัวอักษร / Total In Words:\n{total_words}"
    ws[f'A{curr_row}'].font = font_cell_bold
    ws[f'A{curr_row}'].alignment = Alignment(horizontal='left', vertical='center', wrap_text=True)
    ws[f'A{curr_row}'].fill = fill_brand_light
    for col in ['A', 'B', 'C']:
        ws[f'{col}{curr_row}'].border = border_thin_all

    ws[f'D{curr_row}'] = "ราคาสินค้า / Subtotal"
    ws[f'D{curr_row}'].font = font_cell
    ws[f'D{curr_row}'].alignment = Alignment(horizontal='right', vertical='center')
    ws[f'D{curr_row}'].border = border_thin_all

    ws[f'E{curr_row}'] = total_val
    ws[f'E{curr_row}'].font = font_cell_bold
    ws[f'E{curr_row}'].number_format = '฿#,##0.00'
    ws[f'E{curr_row}'].alignment = Alignment(horizontal='right', vertical='center')
    ws[f'E{curr_row}'].border = border_thin_all
    curr_row += 1

    pay_method_th = "เงินสด (CASH)" if doc.payment_method == "CASH" else ("โอนเงิน (TRANSFER)" if doc.payment_method == "TRANSFER" else "เช็ค (CHEQUE)")
    ws.merge_cells(f'A{curr_row}:C{curr_row}')
    ws[f'A{curr_row}'] = f"ได้รับเงินแล้ว / PAYMENT RECEIVED: {pay_method_th}"
    ws[f'A{curr_row}'].font = font_cell_bold
    ws[f'A{curr_row}'].alignment = Alignment(horizontal='left', vertical='center')
    for col in ['A', 'B', 'C']:
        ws[f'{col}{curr_row}'].border = border_thin_all

    ws[f'D{curr_row}'] = "รวมทั้งสิ้น / Grand Total"
    ws[f'D{curr_row}'].font = font_cell_bold
    ws[f'D{curr_row}'].alignment = Alignment(horizontal='right', vertical='center')
    ws[f'D{curr_row}'].fill = fill_total
    ws[f'D{curr_row}'].border = border_double_bottom

    ws[f'E{curr_row}'] = total_val
    ws[f'E{curr_row}'].font = font_cell_bold
    ws[f'E{curr_row}'].number_format = '฿#,##0.00'
    ws[f'E{curr_row}'].alignment = Alignment(horizontal='right', vertical='center')
    ws[f'E{curr_row}'].fill = fill_total
    ws[f'E{curr_row}'].border = border_double_bottom
    curr_row += 2

    ws.merge_cells(f'D{curr_row}:E{curr_row}')
    receiver_name = doc.received_by or ""
    ws[f'D{curr_row}'] = f"/ {receiver_name} /" if receiver_name else "____________________"
    ws[f'D{curr_row}'].font = font_cell_italic
    ws[f'D{curr_row}'].alignment = Alignment(horizontal='center', vertical='center')
    curr_row += 1

    ws.merge_cells(f'D{curr_row}:E{curr_row}')
    ws[f'D{curr_row}'] = "ผู้รับเงิน / Received By"
    ws[f'D{curr_row}'].font = font_cell_bold
    ws[f'D{curr_row}'].alignment = Alignment(horizontal='center', vertical='center')
    curr_row += 1

    ws.merge_cells(f'D{curr_row}:E{curr_row}')
    ws[f'D{curr_row}'] = "Authorized Signature"
    ws[f'D{curr_row}'].font = font_co_detail
    ws[f'D{curr_row}'].alignment = Alignment(horizontal='center', vertical='center')
    curr_row += 1

    ws.merge_cells(f'D{curr_row}:E{curr_row}')
    rec_date_str = format_thai_date(doc.received_date) if doc.received_date else "____________________"
    ws[f'D{curr_row}'] = f"วันที่ / Date: {rec_date_str}"
    ws[f'D{curr_row}'].font = font_cell
    ws[f'D{curr_row}'].alignment = Alignment(horizontal='center', vertical='center')

    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()

def generate_documents_summary_excel(docs: List[Document], title_subtitle: str = "") -> bytes:
    import openpyxl
    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
    from io import BytesIO

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "รายงานสรุปเอกสาร"
    ws.views.sheetView[0].showGridLines = True

    FONT_FAMILY = "Tahoma"
    COLOR_PRIMARY = "1A1A1A"
    COLOR_LIGHT_BG = "F7F5F0"
    COLOR_TOTAL_BG = "EFECE6"
    COLOR_BORDER = "D4CFC7"

    font_title = Font(name=FONT_FAMILY, size=15, bold=True, color=COLOR_PRIMARY)
    font_subtitle = Font(name=FONT_FAMILY, size=9.5, color="555555")
    font_tbl_hdr = Font(name=FONT_FAMILY, size=10, bold=True, color=COLOR_PRIMARY)
    font_cell = Font(name=FONT_FAMILY, size=9.5, color="222222")
    font_cell_bold = Font(name=FONT_FAMILY, size=9.5, bold=True, color=COLOR_PRIMARY)

    fill_hdr = PatternFill(start_color=COLOR_LIGHT_BG, end_color=COLOR_LIGHT_BG, fill_type="solid")
    fill_total = PatternFill(start_color=COLOR_TOTAL_BG, end_color=COLOR_TOTAL_BG, fill_type="solid")

    border_thin = Border(
        left=Side(style='thin', color=COLOR_BORDER),
        right=Side(style='thin', color=COLOR_BORDER),
        top=Side(style='thin', color=COLOR_BORDER),
        bottom=Side(style='thin', color=COLOR_BORDER)
    )
    border_double_bottom = Border(
        left=Side(style='thin', color=COLOR_BORDER),
        right=Side(style='thin', color=COLOR_BORDER),
        top=Side(style='thin', color=COLOR_BORDER),
        bottom=Side(style='double', color=COLOR_PRIMARY)
    )

    ws.column_dimensions['A'].width = 10
    ws.column_dimensions['B'].width = 18
    ws.column_dimensions['C'].width = 14
    ws.column_dimensions['D'].width = 28
    ws.column_dimensions['E'].width = 36
    ws.column_dimensions['F'].width = 12
    ws.column_dimensions['G'].width = 18
    ws.column_dimensions['H'].width = 16
    ws.column_dimensions['I'].width = 18

    ws.row_dimensions[1].height = 10
    ws.row_dimensions[2].height = 22
    ws.row_dimensions[3].height = 18
    ws.row_dimensions[4].height = 18
    ws.row_dimensions[5].height = 10

    # Embed Guasha House logo if exists
    import os
    from openpyxl.drawing.image import Image as XLImage
    logo_path = "static/logo.png"
    if os.path.exists(logo_path):
        try:
            img = XLImage(logo_path)
            img.width = 62
            img.height = 50
            ws.add_image(img, 'A2')
        except Exception:
            pass

    font_sub_brand = Font(name=FONT_FAMILY, size=10, bold=True, color="B39268")

    ws.merge_cells('B2:I2')
    ws['B2'] = "บริษัท กัวซา เฮ้าส์ จำกัด"
    ws['B2'].font = font_title
    ws['B2'].alignment = Alignment(horizontal='left', vertical='center')

    ws.merge_cells('B3:I3')
    ws['B3'] = "GUASHA HOUSE CO., LTD.  |  รายงานตารางรายการเอกสาร (DOCUMENTS LIST REPORT)"
    ws['B3'].font = font_sub_brand
    ws['B3'].alignment = Alignment(horizontal='left', vertical='center')

    ws.merge_cells('B4:I4')
    ws['B4'] = f"พิมพ์รายงาน ณ วันที่: {datetime.datetime.now().strftime('%d/%m/%Y %H:%M')} {title_subtitle}"
    ws['B4'].font = font_subtitle
    ws['B4'].alignment = Alignment(horizontal='left', vertical='center')

    headers = [
        ('A6', 'ลำดับ', Alignment(horizontal='center', vertical='center')),
        ('B6', 'เลขที่เอกสาร', Alignment(horizontal='center', vertical='center')),
        ('C6', 'วันที่', Alignment(horizontal='center', vertical='center')),
        ('D6', 'ชื่อลูกค้า', Alignment(horizontal='left', vertical='center')),
        ('E6', 'รายการสินค้า', Alignment(horizontal='left', vertical='center')),
        ('F6', 'จำนวนรวม', Alignment(horizontal='center', vertical='center')),
        ('G6', 'ยอดเงินรวม (บาท)', Alignment(horizontal='right', vertical='center')),
        ('H6', 'วิธีชำระเงิน', Alignment(horizontal='center', vertical='center')),
        ('I6', 'ผู้รับเงิน', Alignment(horizontal='left', vertical='center')),
    ]
    ws.row_dimensions[6].height = 24
    for cell_id, text_val, align in headers:
        c = ws[cell_id]
        c.value = text_val
        c.font = font_tbl_hdr
        c.fill = fill_hdr
        c.alignment = align
        c.border = border_thin

    curr_row = 7
    total_sales = 0.0
    for idx, d in enumerate(docs, 1):
        ws.row_dimensions[curr_row].height = 20

        item_names = [f"{it.description} (x{int(it.quantity) if it.quantity == int(it.quantity) else it.quantity})" for it in (d.items or [])]
        items_str = ", ".join(item_names) if item_names else "-"
        total_items_qty = sum(it.quantity or 0 for it in (d.items or []))
        amount = float(d.total_amount_after_vat or d.total_amount_before_vat or 0)
        total_sales += amount

        pay_th = "เงินสด" if d.payment_method == "CASH" else ("โอนเงิน" if d.payment_method == "TRANSFER" else "เช็ค")

        ws[f'A{curr_row}'].value = idx
        ws[f'A{curr_row}'].alignment = Alignment(horizontal='center', vertical='center')

        ws[f'B{curr_row}'].value = d.document_number or ""
        ws[f'B{curr_row}'].alignment = Alignment(horizontal='center', vertical='center')
        ws[f'B{curr_row}'].font = font_cell_bold

        ws[f'C{curr_row}'].value = format_thai_date(d.date)
        ws[f'C{curr_row}'].alignment = Alignment(horizontal='center', vertical='center')

        ws[f'D{curr_row}'].value = d.customer_name or "-"
        ws[f'D{curr_row}'].alignment = Alignment(horizontal='left', vertical='center')

        ws[f'E{curr_row}'].value = items_str
        ws[f'E{curr_row}'].alignment = Alignment(horizontal='left', vertical='center')

        ws[f'F{curr_row}'].value = total_items_qty
        ws[f'F{curr_row}'].alignment = Alignment(horizontal='center', vertical='center')
        ws[f'F{curr_row}'].number_format = '#,##0'

        ws[f'G{curr_row}'].value = amount
        ws[f'G{curr_row}'].alignment = Alignment(horizontal='right', vertical='center')
        ws[f'G{curr_row}'].number_format = '฿#,##0.00'

        ws[f'H{curr_row}'].value = pay_th
        ws[f'H{curr_row}'].alignment = Alignment(horizontal='center', vertical='center')

        ws[f'I{curr_row}'].value = d.received_by or d.created_by_username or "-"
        ws[f'I{curr_row}'].alignment = Alignment(horizontal='left', vertical='center')

        for col in ['A', 'B', 'C', 'D', 'E', 'F', 'G', 'H', 'I']:
            c = ws[f'{col}{curr_row}']
            c.font = font_cell if col != 'B' and col != 'G' else font_cell_bold
            c.border = border_thin

        curr_row += 1

    ws.row_dimensions[curr_row].height = 24
    ws.merge_cells(f'A{curr_row}:F{curr_row}')
    ws[f'A{curr_row}'] = f"รวมทั้งสิ้น ({len(docs)} รายการ)"
    ws[f'A{curr_row}'].font = font_tbl_hdr
    ws[f'A{curr_row}'].alignment = Alignment(horizontal='right', vertical='center')
    ws[f'A{curr_row}'].fill = fill_total

    for col in ['A', 'B', 'C', 'D', 'E', 'F']:
        ws[f'{col}{curr_row}'].border = border_double_bottom

    ws[f'G{curr_row}'].value = total_sales
    ws[f'G{curr_row}'].font = font_tbl_hdr
    ws[f'G{curr_row}'].number_format = '฿#,##0.00'
    ws[f'G{curr_row}'].alignment = Alignment(horizontal='right', vertical='center')
    ws[f'G{curr_row}'].fill = fill_total
    ws[f'G{curr_row}'].border = border_double_bottom

    ws[f'H{curr_row}'].border = border_double_bottom
    ws[f'H{curr_row}'].fill = fill_total
    ws[f'I{curr_row}'].border = border_double_bottom
    ws[f'I{curr_row}'].fill = fill_total

    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()

@app.get("/api/documents/export-excel")
@app.get("/api/documents/export/excel")
@app.get("/print/summary/excel")
def export_documents_summary_excel_endpoint(
    ids: Optional[str] = None,
    query: Optional[str] = None,
    year: Optional[str] = None,
    month: Optional[str] = None,
    start_month: Optional[str] = None,
    end_month: Optional[str] = None,
    payment_method: Optional[str] = None,
    sort: Optional[str] = "desc",
    db: Session = Depends(get_db),
    current_user: Optional[User] = Depends(get_current_user_from_cookie)
):
    if not current_user:
        return RedirectResponse(url="/login", status_code=status.HTTP_303_SEE_OTHER)

    q = db.query(Document).options(joinedload(Document.items))
    subtitle_parts = []

    if ids and ids.strip():
        id_list = [int(x.strip()) for x in ids.split(',') if x.strip().isdigit()]
        if id_list:
            q = q.filter(Document.id.in_(id_list))
            subtitle_parts.append(f"รายการที่เลือก {len(id_list)} รายการ")
    else:
        if query and query.strip():
            search_filter = or_(
                Document.document_number.like(f"%{query.strip()}%"),
                Document.customer_name.like(f"%{query.strip()}%")
            )
            q = q.filter(search_filter)
            subtitle_parts.append(f"ค้นหา: {query.strip()}")

        s_m = start_month or month
        e_m = end_month or s_m
        if s_m and s_m.strip() and s_m.strip() != "ALL":
            try:
                s_val = int(s_m.strip())
                e_val = int(e_m.strip()) if (e_m and e_m.strip() and e_m.strip() != "ALL") else s_val
                if s_val > e_val:
                    s_val, e_val = e_val, s_val
                allowed_months = [f"{m:02d}" for m in range(s_val, e_val + 1)]
                if year and year.strip() and year.strip() != "ALL":
                    q = q.filter(or_(*[Document.date.like(f"{year.strip()}-{m}-%") for m in allowed_months]))
                    subtitle_parts.append(f"เดือน {s_val:02d}-{e_val:02d} ปี {int(year.strip())+543}")
                else:
                    q = q.filter(or_(*[Document.date.like(f"%-{m}-%") for m in allowed_months]))
                    subtitle_parts.append(f"เดือน {s_val:02d}-{e_val:02d}")
            except ValueError:
                pass
        elif year and year.strip() and year.strip() != "ALL":
            q = q.filter(Document.date.like(f"{year.strip()}-%"))
            subtitle_parts.append(f"ประจำปี {int(year.strip())+543}")

        if payment_method and payment_method.strip() and payment_method.strip() != "ALL":
            q = q.filter(Document.payment_method == payment_method.strip())
            pay_name = "เงินสด" if payment_method.strip() == "CASH" else ("โอนเงิน" if payment_method.strip() == "TRANSFER" else "เช็ค")
            subtitle_parts.append(f"วิธีชำระ: {pay_name}")

    docs = q.all()

    def doc_sort_key(d):
        try:
            parts = (d.document_number or '').split('-')
            if len(parts) >= 3:
                return (int(parts[1]), int(parts[2]))
        except Exception:
            pass
        return (0, d.id or 0)

    docs.sort(key=doc_sort_key, reverse=(sort != "asc"))

    subtitle_str = " | ".join(subtitle_parts)
    if subtitle_str:
        subtitle_str = f"({subtitle_str})"

    excel_bytes = generate_documents_summary_excel(docs, subtitle_str)
    filename = f"รายงานสรุปเอกสาร_กัวซาเฮ้าส์_{datetime.datetime.now().strftime('%Y%m%d')}.xlsx"
    encoded_filename = quote(filename)

    return Response(
        content=excel_bytes,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": f"attachment; filename=\"documents_report.xlsx\"; filename*=UTF-8''{encoded_filename}",
            "Cache-Control": "no-cache, no-store, must-revalidate"
        }
    )

@app.get("/api/documents/{doc_id}/export-excel")
@app.get("/print/{doc_id}/excel")
def export_invoice_excel(
    doc_id: int, 
    token: Optional[str] = None,
    db: Session = Depends(get_db), 
    current_user: Optional[User] = Depends(get_current_user_from_cookie)
):
    doc = db.query(Document).filter(Document.id == doc_id).first()
    if not doc:
        raise HTTPException(status_code=404, detail="ไม่พบเอกสารที่ต้องการส่งออก")
        
    if not current_user:
        if not token or token != doc.share_token:
            return RedirectResponse(url="/login", status_code=status.HTTP_303_SEE_OTHER)

    doc.vat_amount = 0.0
    doc.total_amount_after_vat = doc.total_amount_before_vat
    doc.total_amount_text = bahttext(doc.total_amount_before_vat)

    excel_bytes = generate_single_invoice_excel(doc)
    doc_num = doc.document_number or f"HS_{doc.id}"
    filename = f"ใบเสร็จรับเงิน_{doc_num}.xlsx"
    encoded_filename = quote(filename)

    return Response(
        content=excel_bytes,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": f"attachment; filename=\"invoice_{doc.id}.xlsx\"; filename*=UTF-8''{encoded_filename}",
            "Cache-Control": "no-cache, no-store, must-revalidate"
        }
    )


@app.get("/api/documents/{doc_id}")
def get_document(doc_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    doc = db.query(Document).filter(Document.id == doc_id).first()
    if not doc:
        raise HTTPException(status_code=404, detail="ไม่พบเอกสาร")
    
    items_out = []
    for item in sorted(doc.items, key=lambda x: x.item_index):
        items_out.append({
            "description": item.description,
            "quantity": item.quantity,
            "unit_price": item.unit_price,
            "amount": item.amount
        })
        
    return {
        "id": doc.id,
        "document_number": doc.document_number,
        "date": doc.date,
        "customer_id": doc.customer_id,
        "customer_name": doc.customer_name,
        "customer_address": doc.customer_address,
        "customer_tax_id": doc.customer_tax_id,
        "customer_phone": doc.customer_phone,
        "customer_email": doc.customer_email,
        "total_amount_before_vat": doc.total_amount_before_vat,
        "vat_amount": 0.0,
        "total_amount_after_vat": doc.total_amount_before_vat,
        "total_amount_text": bahttext(doc.total_amount_before_vat),
        "payment_method": doc.payment_method,
        "cheque_bank": doc.cheque_bank,
        "cheque_number": doc.cheque_number,
        "cheque_date": doc.cheque_date,
        "cheque_branch": doc.cheque_branch,
        "received_by": doc.received_by,
        "received_date": doc.received_date,
        "shipping_name": doc.shipping_name,
        "shipping_address": doc.shipping_address,
        "payment_slip": doc.payment_slip,
        "signature_url": (doc.signature_url or (
            db.query(User).filter(User.id == doc.created_by_user_id).first().signature_url 
            if (doc.created_by_user_id and db.query(User).filter(User.id == doc.created_by_user_id).first()) 
            else ""
        )) or "",
        "created_by_user_id": doc.created_by_user_id,
        "created_by_username": doc.created_by_username,
        "status": doc.status,
        "items": items_out
    }

@app.put("/api/documents/{doc_id}")
def update_document(doc_id: int, doc_data: DocumentCreateSchema, request: Request, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    doc = db.query(Document).filter(Document.id == doc_id).first()
    if not doc:
        raise HTTPException(status_code=404, detail="ไม่พบเอกสาร")
        
    if not doc_data.items or len(doc_data.items) == 0:
        raise HTTPException(status_code=400, detail="กรุณาระบุรายการสินค้าอย่างน้อย 1 รายการ")
        
    # Re-calculate on backend
    validated_items = []
    subtotal = 0.0
    for idx, item in enumerate(doc_data.items, 1):
        desc = (item.description or "").strip()
        if not desc:
            raise HTTPException(status_code=400, detail=f"กรุณาระบุชื่อรายการสินค้าลำดับที่ {idx}")
        qty = float(item.quantity)
        if qty <= 0:
            raise HTTPException(status_code=400, detail=f"จำนวนสินค้าในรายการลำดับที่ {idx} ต้องมากกว่า 0")
        price = float(item.unit_price)
        if price < 0:
            raise HTTPException(status_code=400, detail=f"ราคาสินค้าในรายการลำดับที่ {idx} ต้องไม่ติดลบ")
        
        item_amt = round(qty * price, 2)
        subtotal += item_amt
        validated_items.append({
            "item_index": idx,
            "description": desc,
            "quantity": qty,
            "unit_price": price,
            "amount": item_amt
        })

    subtotal = round(subtotal, 2)
    vat_amount = 0.0
    total_after_vat = subtotal
    total_text = bahttext(subtotal)

    try:
        with db.begin_nested():
            # Update main record fields
            doc.date = doc_data.date
            doc.customer_id = doc_data.customer_id
            doc.customer_name = doc_data.customer_name.strip()
            doc.customer_address = doc_data.customer_address.strip()
            doc.customer_tax_id = doc_data.customer_tax_id.strip()
            doc.customer_phone = doc_data.customer_phone
            doc.customer_email = doc_data.customer_email
            
            doc.total_amount_before_vat = subtotal
            doc.vat_amount = vat_amount
            doc.total_amount_after_vat = total_after_vat
            doc.total_amount_text = total_text
            
            doc.payment_method = doc_data.payment_method
            doc.cheque_bank = doc_data.cheque_bank if doc_data.payment_method == "CHEQUE" else None
            doc.cheque_number = doc_data.cheque_number if doc_data.payment_method == "CHEQUE" else None
            doc.cheque_date = doc_data.cheque_date if doc_data.payment_method == "CHEQUE" else None
            doc.cheque_branch = doc_data.cheque_branch if doc_data.payment_method == "CHEQUE" else None
            
            doc.received_by = doc_data.received_by
            doc.received_date = doc_data.received_date
            doc.shipping_name = doc_data.shipping_name
            doc.shipping_address = doc_data.shipping_address
            doc.payment_slip = doc_data.payment_slip
            if hasattr(doc_data, "signature_url") and doc_data.signature_url is not None:
                doc.signature_url = doc_data.signature_url.strip() if doc_data.signature_url else None
            
            # Restore stock from old items before deleting
            old_items = db.query(DocumentItem).filter(DocumentItem.document_id == doc.id).all()
            for old_item in old_items:
                if old_item.description:
                    prod = db.query(Product).filter(Product.name == old_item.description.strip()).first()
                    if prod and not prod.is_service:
                        prod.stock_quantity = (prod.stock_quantity or 0) + int(old_item.quantity)
            
            # Clear old items
            db.query(DocumentItem).filter(DocumentItem.document_id == doc.id).delete()
            
            # Add updated items
            for v_item in validated_items:
                new_item = DocumentItem(
                    document_id=doc.id,
                    item_index=v_item["item_index"],
                    description=v_item["description"],
                    quantity=v_item["quantity"],
                    unit_price=v_item["unit_price"],
                    amount=v_item["amount"]
                )
                db.add(new_item)
                
                # Deduct stock for new items
                prod = db.query(Product).filter(Product.name == v_item["description"]).first()
                if prod and not prod.is_service:
                    prod.stock_quantity = max(0, (prod.stock_quantity or 0) - int(v_item["quantity"]))
                
        db.commit()
        
        # Resequence documents chronologically in case date was modified
        try:
            doc_year = doc.date[:4] if doc.date and len(doc.date) >= 4 else "2026"
            resequence_documents(db, doc_year)
            db.commit()
            db.refresh(doc)
        except Exception as e_res:
            print(f"Resequence update warning: {e_res}")
        
        create_audit_log(
            db=db,
            action="UPDATE_DOCUMENT",
            target_type="document",
            target_id=doc.document_number,
            result="success",
            details=json.dumps({"total": total_after_vat, "customer": doc.customer_name}),
            user=current_user,
            request=request
        )
        
        return {"success": True, "document_id": doc.id, "document_number": doc.document_number}
    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        print(f"Error updating document: {e}")
        raise HTTPException(status_code=500, detail="เกิดข้อผิดพลาดในการแก้ไขเอกสาร กรุณาลองใหม่อีกครั้ง")

@app.post("/api/documents/{doc_id}/duplicate")
def duplicate_document(doc_id: int, request: Request, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    old_doc = db.query(Document).filter(Document.id == doc_id).first()
    if not old_doc:
        raise HTTPException(status_code=404, detail="ไม่พบต้นฉบับเอกสาร")
        
    items_list = []
    for item in old_doc.items:
        items_list.append(DocumentItemSchema(
            description=item.description,
            quantity=item.quantity,
            unit_price=item.unit_price
        ))
        
    doc_create_data = DocumentCreateSchema(
        date=datetime.date.today().isoformat(),
        customer_id=old_doc.customer_id,
        customer_name=old_doc.customer_name,
        customer_address=old_doc.customer_address,
        customer_tax_id=old_doc.customer_tax_id,
        customer_phone=old_doc.customer_phone,
        customer_email=old_doc.customer_email,
        payment_method=old_doc.payment_method,
        cheque_bank=old_doc.cheque_bank,
        cheque_number=old_doc.cheque_number,
        cheque_date=old_doc.cheque_date,
        cheque_branch=old_doc.cheque_branch,
        received_by=old_doc.received_by,
        received_date=old_doc.received_date,
        shipping_name=old_doc.shipping_name,
        shipping_address=old_doc.shipping_address,
        payment_slip=old_doc.payment_slip,
        total_amount_before_vat=old_doc.total_amount_before_vat,
        vat_amount=0.0,
        total_amount_after_vat=old_doc.total_amount_before_vat,
        items=items_list
    )
    
    return create_document(doc_create_data, request, db, current_user)

@app.delete("/api/documents/{doc_id}")
def delete_document(doc_id: int, request: Request, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    doc = db.query(Document).filter(Document.id == doc_id).first()
    if not doc:
        raise HTTPException(status_code=404, detail="ไม่พบเอกสาร")
    
    doc_num = doc.document_number
    doc_year = doc.date[:4] if doc.date and len(doc.date) >= 4 else "2026"
    try:
        with db.begin_nested():
            # Restore inventory stock for non-service items
            for item in doc.items:
                if item.description:
                    prod = db.query(Product).filter(Product.name == item.description.strip()).first()
                    if prod and not prod.is_service:
                        prod.stock_quantity = (prod.stock_quantity or 0) + int(item.quantity)
            
            db.delete(doc)
            db.flush()
            # Resequence remaining documents so numbers run continuously without gaps
            resequence_documents(db, doc_year)
        db.commit()
        
        create_audit_log(
            db=db,
            action="DELETE_DOCUMENT",
            target_type="document",
            target_id=doc_num,
            result="success",
            details=json.dumps({"document_number": doc_num}),
            user=current_user,
            request=request
        )
        
        return {"success": True, "message": "ลบเอกสารและจัดเรียงเลขที่เอกสารใหม่ต่อเนื่องสำเร็จ"}
    except Exception as e:
        db.rollback()
        print(f"Error deleting document: {e}")
        raise HTTPException(status_code=500, detail="เกิดข้อผิดพลาดในการลบเอกสาร กรุณาลองใหม่อีกครั้ง")

# ----------------- AVAILABLE YEARS API -----------------
@app.get("/api/years")
def get_available_years(db: Session = Depends(get_db)):
    from database import Document, Expense
    from sqlalchemy import func
    import datetime
    now_year = datetime.date.today().year
    
    # Query distinct 4-digit years from documents and expenses
    doc_years = [str(y[0]) for y in db.query(func.substr(Document.date, 1, 4)).distinct().all() if y[0] and str(y[0]).isdigit() and len(str(y[0])) == 4]
    exp_years = [str(y[0]) for y in db.query(func.substr(Expense.date, 1, 4)).distinct().all() if y[0] and str(y[0]).isdigit() and len(str(y[0])) == 4]
    
    # Base years to always provide a good range
    base_years = ["2024", "2025", "2026", "2027", str(now_year), str(now_year + 1)]
    all_years = set(doc_years + exp_years + base_years)
    
    sorted_years = sorted(list(all_years), key=lambda x: int(x))
    return {"years": sorted_years}

# ----------------- DATA MIGRATION SYNC API -----------------
@app.get("/api/admin/data-sync/export")
def export_data_sync(token: str, db: Session = Depends(get_db)):
    if token != "gh_migration_secret_2026_coolify":
        raise HTTPException(status_code=403, detail="Forbidden")
    
    import datetime
    import base64
    from database import (
        User, Customer, Region, Branch, Product,
        Document, DocumentItem, Expense, VideoCourse,
        SlideBanner, SiteSetting, AuditLog
    )
    
    def serialize_row(row):
        d = {}
        for col in row.__table__.columns:
            val = getattr(row, col.name)
            if isinstance(val, (datetime.datetime, datetime.date)):
                d[col.name] = val.isoformat()
            elif isinstance(val, bytes):
                d[col.name] = "__bytes__:" + base64.b64encode(val).decode('utf-8')
            else:
                d[col.name] = val
        return d

    models = {
        "users": User,
        "customers": Customer,
        "regions": Region,
        "branches": Branch,
        "products": Product,
        "documents": Document,
        "document_items": DocumentItem,
        "expenses": Expense,
        "video_courses": VideoCourse,
        "slide_banners": SlideBanner,
        "site_settings": SiteSetting,
        "audit_logs": AuditLog
    }
    
    data = {}
    for name, model in models.items():
        try:
            rows = db.query(model).all()
            data[name] = [serialize_row(r) for r in rows]
        except Exception as e:
            print(f"Error exporting table {name}: {e}")
            data[name] = []
        
    return data

@app.post("/api/admin/data-sync/import")
def import_data_sync(token: str, payload: dict, db: Session = Depends(get_db)):
    if token != "gh_migration_secret_2026_coolify":
        raise HTTPException(status_code=403, detail="Forbidden")
        
    import datetime
    import base64
    from database import (
        User, Customer, Region, Branch, Product,
        Document, DocumentItem, Expense, VideoCourse,
        SlideBanner, SiteSetting, AuditLog
    )
    from sqlalchemy import text
    
    models = {
        "users": User,
        "customers": Customer,
        "regions": Region,
        "branches": Branch,
        "products": Product,
        "documents": Document,
        "document_items": DocumentItem,
        "expenses": Expense,
        "video_courses": VideoCourse,
        "slide_banners": SlideBanner,
        "site_settings": SiteSetting,
        "audit_logs": AuditLog
    }
    
    counts = {}
    for name, model in models.items():
        rows = payload.get(name, [])
        counts[name] = len(rows)
        for r_dict in rows:
            obj_id = r_dict.get('id')
            existing = db.query(model).filter(model.id == obj_id).first() if obj_id else None
            
            clean_dict = {}
            for k, v in r_dict.items():
                if k not in model.__table__.columns:
                    continue
                col_type = str(model.__table__.columns[k].type).upper()
                if isinstance(v, str) and v.startswith("__bytes__:"):
                    clean_dict[k] = base64.b64decode(v[len("__bytes__:"):])
                elif 'DATETIME' in col_type or 'DATE' in col_type:
                    if isinstance(v, str) and ('T' in v or '-' in v):
                        try:
                            clean_dict[k] = datetime.datetime.fromisoformat(v)
                        except Exception:
                            clean_dict[k] = v
                    else:
                        clean_dict[k] = v
                else:
                    clean_dict[k] = v
                    
            if existing:
                for k, v in clean_dict.items():
                    setattr(existing, k, v)
            else:
                new_obj = model(**clean_dict)
                db.add(new_obj)
        db.flush()
        
    # Reset postgres sequences for all tables if running on postgresql
    bind_url = str(db.bind.url) if db.bind else ""
    if "postgresql" in bind_url:
        for name in models.keys():
            try:
                db.execute(text(f"SELECT setval(pg_get_serial_sequence('{name}', 'id'), coalesce(max(id), 1), max(id) IS NOT null) FROM {name};"))
            except Exception:
                pass
                
    db.commit()
    return {"status": "success", "imported_counts": counts}

# ----------------- DASHBOARD API -----------------
@app.get("/api/dashboard/stats")
def get_dashboard_stats(
    year: Optional[str] = None,
    month: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    from database import Expense
    import datetime
    
    now = datetime.date.today()
    target_year = int(year) if (year and year.isdigit()) else now.year
    
    # Base queries according to year & month filter
    doc_query = db.query(Document)
    exp_query = db.query(Expense)
    
    if month and month != "ALL" and month.isdigit():
        m_int = int(month)
        pattern = f"{target_year}-{m_int:02d}-%"
        doc_query = doc_query.filter(Document.date.like(pattern))
        exp_query = exp_query.filter(Expense.date.like(pattern))
    elif year and year != "ALL":
        pattern = f"{target_year}-%"
        doc_query = doc_query.filter(Document.date.like(pattern))
        exp_query = exp_query.filter(Expense.date.like(pattern))
        
    sales_sum = doc_query.with_entities(func.sum(Document.total_amount_after_vat)).scalar()
    total_sales = float(sales_sum) if sales_sum else 0.0
    
    exp_sum = exp_query.with_entities(func.sum(Expense.amount)).scalar()
    total_expenses = float(exp_sum) if exp_sum else 0.0
    
    net_profit = total_sales - total_expenses
    
    total_docs = doc_query.count()
    total_cust = db.query(Customer).count()
    
    # 12 Months breakdown for Dashboard Chart for target_year (Bulk 2-query aggregation for fast response)
    year_pattern = f"{target_year}-%"
    year_docs = db.query(Document.date, Document.total_amount_after_vat).filter(
        Document.date.like(year_pattern)
    ).all()
    
    year_exps = db.query(Expense.date, Expense.amount).filter(
        Expense.date.like(year_pattern)
    ).all()
    
    sales_by_month = {m: 0.0 for m in range(1, 13)}
    expenses_by_month = {m: 0.0 for m in range(1, 13)}
    
    for doc_date, amount in year_docs:
        if doc_date and len(doc_date) >= 7:
            try:
                m = int(doc_date.split("-")[1])
                if 1 <= m <= 12:
                    sales_by_month[m] += float(amount or 0.0)
            except Exception:
                pass
                
    for exp_date, amount in year_exps:
        if exp_date and len(exp_date) >= 7:
            try:
                m = int(exp_date.split("-")[1])
                if 1 <= m <= 12:
                    expenses_by_month[m] += float(amount or 0.0)
            except Exception:
                pass

    months_chart_data = []
    months_th = ["ม.ค.", "ก.พ.", "มี.ค.", "เม.ย.", "พ.ค.", "มิ.ย.", "ก.ค.", "ส.ค.", "ก.ย.", "ต.ค.", "พ.ย.", "ธ.ค."]
    for m in range(1, 13):
        s_val = sales_by_month[m]
        e_val = expenses_by_month[m]
        months_chart_data.append({
            "month_num": m,
            "month_name": months_th[m-1],
            "sales": s_val,
            "expenses": e_val,
            "profit": s_val - e_val
        })

    # Recent documents (5)
    recent_docs = db.query(Document).order_by(Document.id.desc()).limit(5).all()
    recent_list = []
    for doc in recent_docs:
        recent_list.append({
            "id": doc.id,
            "document_number": doc.document_number,
            "date": doc.date,
            "customer_name": doc.customer_name,
            "total_amount": doc.total_amount_after_vat,
            "created_by": doc.created_by_username,
            "status": doc.status
        })
        
    return {
        "total_documents": total_docs,
        "monthly_documents": total_docs,
        "total_sales": total_sales,
        "total_expenses": total_expenses,
        "net_profit": net_profit,
        "total_customers": total_cust,
        "monthly_sales": total_sales,
        "monthly_expenses": total_expenses,
        "net_profit_month": net_profit,
        "months_chart_data": months_chart_data,
        "recent_documents": recent_list
    }

# ----------------- REPORTS API -----------------
@app.get("/api/reports/summary")
def get_reports_summary(year: Optional[str] = None, month: Optional[str] = None, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    if not year:
        year = str(datetime.date.today().year)
        
    # Generate data for months Jan-Dec using 1 bulk query
    year_pattern = f"{year}-%"
    year_docs = db.query(Document.date, Document.total_amount_after_vat, Document.vat_amount).filter(
        Document.date.like(year_pattern)
    ).all()
    
    monthly_stats = {m: {"sales": 0.0, "vat": 0.0, "count": 0} for m in range(1, 13)}
    for doc_date, sales, vat in year_docs:
        if doc_date and len(doc_date) >= 7:
            try:
                m = int(doc_date.split("-")[1])
                if 1 <= m <= 12:
                    monthly_stats[m]["sales"] += float(sales or 0.0)
                    monthly_stats[m]["vat"] += float(vat or 0.0)
                    monthly_stats[m]["count"] += 1
            except Exception:
                pass

    months_data = []
    months_th = ["ม.ค.", "ก.พ.", "มี.ค.", "เม.ย.", "พ.ค.", "มิ.ย.", "ก.ค.", "ส.ค.", "ก.ย.", "ต.ค.", "พ.ย.", "ธ.ค."]
    for m in range(1, 13):
        months_data.append({
            "month_num": m,
            "month_name": months_th[m-1],
            "sales": monthly_stats[m]["sales"],
            "vat": monthly_stats[m]["vat"],
            "count": monthly_stats[m]["count"]
        })
        
    # Determine date pattern for filtered breakdown (year only or specific month)
    if month and month != "ALL" and month != "":
        try:
            m_int = int(month)
            date_filter_pattern = f"{year}-{m_int:02d}-%"
        except ValueError:
            date_filter_pattern = f"{year}-%"
    else:
        date_filter_pattern = f"{year}-%"

    # Get payment methods breakdown for the selected period
    cash_sum = db.query(func.sum(Document.total_amount_after_vat)).filter(
        and_(Document.date.like(date_filter_pattern), Document.payment_method == "CASH")
    ).scalar()
    cash_sum = float(cash_sum) if cash_sum else 0.0

    transfer_sum = db.query(func.sum(Document.total_amount_after_vat)).filter(
        and_(Document.date.like(date_filter_pattern), Document.payment_method == "TRANSFER")
    ).scalar()
    transfer_sum = float(transfer_sum) if transfer_sum else 0.0
    
    cheque_sum = db.query(func.sum(Document.total_amount_after_vat)).filter(
        and_(Document.date.like(date_filter_pattern), Document.payment_method == "CHEQUE")
    ).scalar()
    cheque_sum = float(cheque_sum) if cheque_sum else 0.0

    # Total sales in selected period
    period_sales_sum = db.query(func.sum(Document.total_amount_after_vat)).filter(
        Document.date.like(date_filter_pattern)
    ).scalar()
    period_sales = float(period_sales_sum) if period_sales_sum else 0.0
    
    # Get expenses breakdown for the selected period by category
    from database import Expense
    expense_data = db.query(
        Expense.category,
        func.sum(Expense.amount)
    ).filter(
        Expense.date.like(date_filter_pattern)
    ).group_by(
        Expense.category
    ).all()
    
    expenses_breakdown = []
    total_expenses = 0.0
    for cat, amt in expense_data:
        amt_val = float(amt) if amt else 0.0
        expenses_breakdown.append({
            "category": cat,
            "amount": amt_val
        })
        total_expenses += amt_val

    # ----------------- PRODUCT SALES BREAKDOWN -----------------
    # Query DocumentItem quantities and amounts for the selected period
    all_products = db.query(Product).order_by(Product.code.asc()).all()
    
    item_sales_query = db.query(
        DocumentItem.description,
        func.sum(DocumentItem.quantity).label("total_qty"),
        func.sum(DocumentItem.amount).label("total_amount")
    ).join(Document, DocumentItem.document_id == Document.id).filter(
        Document.date.like(date_filter_pattern)
    ).group_by(DocumentItem.description).all()
    
    product_sales_dict = {}
    
    # Initialize all catalog products with 0 sales
    for p in all_products:
        product_sales_dict[p.name.strip()] = {
            "id": p.id,
            "code": p.code or "",
            "name": p.name,
            "description": p.description or "",
            "unit_price": p.unit_price,
            "stock_quantity": p.stock_quantity,
            "is_service": p.is_service,
            "image_url": p.image_url or "",
            "sold_qty": 0,
            "total_amount": 0.0
        }
        
    # Populate sales from documents
    for desc, qty, amt in item_sales_query:
        desc_clean = desc.strip() if desc else ""
        qty_val = int(qty) if qty else 0
        amt_val = float(amt) if amt else 0.0
        
        # Check if matched an existing product in dict
        matched = False
        for p_name in list(product_sales_dict.keys()):
            if desc_clean == p_name or desc_clean.startswith(p_name) or p_name.startswith(desc_clean):
                product_sales_dict[p_name]["sold_qty"] += qty_val
                product_sales_dict[p_name]["total_amount"] += amt_val
                matched = True
                break
                
        if not matched and desc_clean:
            # Custom/ad-hoc item
            product_sales_dict[desc_clean] = {
                "id": None,
                "code": "CUSTOM",
                "name": desc_clean,
                "description": "-",
                "unit_price": amt_val / (qty_val or 1),
                "stock_quantity": 0,
                "is_service": False,
                "image_url": "",
                "sold_qty": qty_val,
                "total_amount": amt_val
            }
            
    product_sales = list(product_sales_dict.values())
    # Sort by sold_qty descending, then total_amount descending
    product_sales.sort(key=lambda x: (x["sold_qty"], x["total_amount"]), reverse=True)
    
    total_items_sold = sum(p["sold_qty"] for p in product_sales)
        
    return {
        "year": year,
        "month": month or "ALL",
        "months_data": months_data,
        "cash_sales": cash_sum,
        "transfer_sales": transfer_sum,
        "cheque_sales": cheque_sum,
        "total_sales": period_sales,
        "expenses_breakdown": expenses_breakdown,
        "total_expenses": total_expenses,
        "product_sales": product_sales,
        "total_items_sold": total_items_sold
    }

# ----------------- NEW SCHEMA DEFINITIONS -----------------
class BranchCreateSchema(BaseModel):
    name: str
    region: str
    address: str
    phone: Optional[str] = ""
    map_pin: Optional[str] = ""
    image_url: Optional[str] = ""

class ExpenseCreateSchema(BaseModel):
    voucher_number: Optional[str] = ""
    date: str
    category: str
    pay_to: Optional[str] = ""
    address: Optional[str] = ""
    tax_id: Optional[str] = ""
    description: Optional[str] = ""
    items_json: Optional[str] = "[]"
    subtotal: Optional[float] = 0.0
    withholding_tax_percent: Optional[float] = 0.0
    withholding_tax_amount: Optional[float] = 0.0
    amount: float
    net_amount: Optional[float] = 0.0
    payment_method: Optional[str] = "transfer"
    attachments_json: Optional[str] = None
    note: Optional[str] = ""

class ExpenseCategoryCreateSchema(BaseModel):
    name: str

# ----------------- REGIONS API -----------------
class RegionCreateSchema(BaseModel):
    name: str

@app.get("/api/regions")
def get_regions(db: Session = Depends(get_db)):
    from database import Region
    return db.query(Region).order_by(Region.display_order, Region.name).all()

@app.post("/api/admin/regions")
def create_region(data: RegionCreateSchema, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    from database import Region
    name = data.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="ชื่อภูมิภาคห้ามว่าง")
    existing = db.query(Region).filter(Region.name == name).first()
    if existing:
        raise HTTPException(status_code=400, detail="มีภูมิภาคนี้อยู่แล้ว")
    max_order = db.query(Region).count()
    new_region = Region(name=name, display_order=max_order)
    db.add(new_region)
    db.commit()
    db.refresh(new_region)
    return {"success": True, "region": {"id": new_region.id, "name": new_region.name, "display_order": new_region.display_order}}

@app.delete("/api/admin/regions/{region_id}")
def delete_region(region_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    from database import Region
    region = db.query(Region).filter(Region.id == region_id).first()
    if not region:
        raise HTTPException(status_code=404, detail="ไม่พบภูมิภาค")
    db.delete(region)
    db.commit()
    return {"success": True, "message": "ลบภูมิภาคสำเร็จ"}

# ----------------- BRANCHES API -----------------
@app.get("/api/branches")
def get_branches(db: Session = Depends(get_db)):
    from database import Branch
    branches = db.query(Branch).order_by(Branch.region, Branch.name).all()
    result = []
    for b in branches:
        img_url = b.image_url or ""
        if img_url.startswith("data:image/"):
            img_url = f"/api/branches/{b.id}/image"
        result.append({
            "id": b.id,
            "name": b.name,
            "region": b.region,
            "address": b.address,
            "phone": b.phone,
            "map_pin": b.map_pin,
            "image_url": img_url,
            "created_at": b.created_at
        })
    return result

@app.get("/api/branches/{branch_id}/image")
def get_branch_image(branch_id: int, db: Session = Depends(get_db)):
    from database import Branch
    b = db.query(Branch).filter(Branch.id == branch_id).first()
    if not b or not b.image_url:
        raise HTTPException(status_code=404, detail="Image not found")
    resp = _serve_data_uri_image(b.image_url, max_width=800)
    if resp is not None:
        return resp
    return RedirectResponse(url=b.image_url)

@app.post("/api/branches")
def create_branch(branch_data: BranchCreateSchema, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    from database import Branch
    new_br = Branch(
        name=branch_data.name,
        region=branch_data.region,
        address=branch_data.address,
        phone=branch_data.phone,
        map_pin=branch_data.map_pin,
        image_url=branch_data.image_url
    )
    db.add(new_br)
    db.commit()
    return {"success": True, "message": "เพิ่มข้อมูลสาขาสำเร็จ", "branch_id": new_br.id}

@app.put("/api/branches/{branch_id}")
def update_branch(branch_id: int, branch_data: BranchCreateSchema, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    from database import Branch
    br = db.query(Branch).filter(Branch.id == branch_id).first()
    if not br:
        raise HTTPException(status_code=404, detail="ไม่พบสาขา")
    br.name = branch_data.name
    br.region = branch_data.region
    br.address = branch_data.address
    br.phone = branch_data.phone
    br.map_pin = branch_data.map_pin
    br.image_url = branch_data.image_url
    db.commit()
    return {"success": True, "message": "แก้ไขข้อมูลสาขาสำเร็จ"}

@app.delete("/api/branches/{branch_id}")
def delete_branch(branch_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    from database import Branch
    br = db.query(Branch).filter(Branch.id == branch_id).first()
    if not br:
        raise HTTPException(status_code=404, detail="ไม่พบสาขา")
    db.delete(br)
    db.commit()
    return {"success": True, "message": "ลบข้อมูลสาขาสำเร็จ"}

# ----------------- EXPENSES API -----------------
@app.get("/api/expenses/categories")
def get_expense_categories(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    from database import Expense, SiteSetting
    import json
    
    distinct_cats = db.query(Expense.category).distinct().all()
    cats = [c[0] for c in distinct_cats if c[0]]
    defaults = ["ค่าสินค้า/วัตถุดิบ", "ค่าเช่า/สถานที่", "ค่าเงินเดือน/ค่าแรง", "ค่าการตลาด/โฆษณา", "ค่าน้ำ/ค่าไฟ/สาธารณูปโภค", "ค่าใช้จ่ายทั่วไป"]
    
    # Mapping legacy names to clean official names
    legacy_map = {
        "ค่าน้ำ-ค่าไฟ": "ค่าน้ำ/ค่าไฟ/สาธารณูปโภค",
        "ค่าเช่าสถานที่": "ค่าเช่า/สถานที่",
        "ค่าแรง/จ้างงาน": "ค่าเงินเดือน/ค่าแรง",
        "ซื้อสินค้าเข้าสต็อก": "ค่าสินค้า/วัตถุดิบ",
        "อื่นๆ": "ค่าใช้จ่ายทั่วไป"
    }
    
    # Custom categories saved in SiteSetting
    custom_setting = db.query(SiteSetting).filter(SiteSetting.key == "custom_expense_categories").first()
    custom_cats = []
    if custom_setting and custom_setting.value:
        try:
            custom_cats = json.loads(custom_setting.value)
        except Exception:
            custom_cats = [c.strip() for c in custom_setting.value.split(",") if c.strip()]

    result = list(defaults)
    for c in custom_cats:
        if c and c not in result:
            result.append(c)

    for c in cats:
        clean_c = legacy_map.get(c, c)
        if clean_c and clean_c not in result:
            result.append(clean_c)
            
    return result

@app.post("/api/expenses/categories")
def add_expense_category(payload: ExpenseCategoryCreateSchema, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    from database import SiteSetting
    import json
    
    name = (payload.name or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="กรุณาระบุชื่อหมวดหมู่รายจ่าย")
        
    custom_setting = db.query(SiteSetting).filter(SiteSetting.key == "custom_expense_categories").first()
    custom_cats = []
    if custom_setting and custom_setting.value:
        try:
            custom_cats = json.loads(custom_setting.value)
        except Exception:
            custom_cats = [c.strip() for c in custom_setting.value.split(",") if c.strip()]
            
    if name not in custom_cats:
        custom_cats.append(name)
        if not custom_setting:
            custom_setting = SiteSetting(key="custom_expense_categories", value=json.dumps(custom_cats, ensure_ascii=False))
            db.add(custom_setting)
        else:
            custom_setting.value = json.dumps(custom_cats, ensure_ascii=False)
        db.commit()
        
    return get_expense_categories(db=db, current_user=current_user)

@app.delete("/api/expenses/categories/{category_name}")
def delete_expense_category(category_name: str, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    from database import SiteSetting
    import json
    
    custom_setting = db.query(SiteSetting).filter(SiteSetting.key == "custom_expense_categories").first()
    if custom_setting and custom_setting.value:
        try:
            custom_cats = json.loads(custom_setting.value)
        except Exception:
            custom_cats = [c.strip() for c in custom_setting.value.split(",") if c.strip()]
        if category_name in custom_cats:
            custom_cats.remove(category_name)
            custom_setting.value = json.dumps(custom_cats, ensure_ascii=False)
            db.commit()
            
    return get_expense_categories(db=db, current_user=current_user)

@app.get("/api/expenses")
def get_expenses(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    from database import Expense
    rows = db.query(Expense).order_by(Expense.date.desc(), Expense.voucher_number.desc(), Expense.id.desc()).all()
    result = []
    for e in rows:
        att_count = 0
        raw_att = getattr(e, "attachments_json", None)
        if raw_att:
            try:
                parsed = json.loads(raw_att)
                if isinstance(parsed, list):
                    att_count = len(parsed)
            except Exception:
                pass
        result.append({
            "id": e.id,
            "voucher_number": e.voucher_number,
            "date": e.date,
            "category": e.category,
            "pay_to": e.pay_to,
            "address": e.address,
            "tax_id": e.tax_id,
            "description": e.description,
            "items_json": e.items_json,
            "subtotal": e.subtotal,
            "withholding_tax_percent": e.withholding_tax_percent,
            "withholding_tax_amount": e.withholding_tax_amount,
            "amount": e.amount,
            "net_amount": e.net_amount,
            "payment_method": getattr(e, "payment_method", None) or "transfer",
            "note": e.note,
            "attachment_count": att_count,
            "created_at": e.created_at
        })
    return result

@app.get("/api/expenses/{exp_id}/attachments")
def get_expense_attachments(exp_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    from database import Expense
    exp = db.query(Expense).filter(Expense.id == exp_id).first()
    if not exp:
        raise HTTPException(status_code=404, detail="ไม่พบรายการรายจ่าย")
    attachments = []
    raw_att = getattr(exp, "attachments_json", None)
    if raw_att:
        try:
            parsed = json.loads(raw_att)
            if isinstance(parsed, list):
                attachments = parsed
        except Exception:
            pass
    return {"attachments": attachments}

@app.get("/api/expenses/{exp_id}/attachments/{idx}")
def serve_expense_attachment(
    exp_id: int,
    idx: int,
    download: int = 0,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    from database import Expense
    from urllib.parse import quote
    exp = db.query(Expense).filter(Expense.id == exp_id).first()
    if not exp:
        raise HTTPException(status_code=404, detail="ไม่พบรายการรายจ่าย")
    attachments = []
    raw_att = getattr(exp, "attachments_json", None)
    if raw_att:
        try:
            parsed = json.loads(raw_att)
            if isinstance(parsed, list):
                attachments = parsed
        except Exception:
            pass
    if idx < 0 or idx >= len(attachments):
        raise HTTPException(status_code=404, detail="ไม่พบไฟล์แนบ")

    att = attachments[idx]
    if isinstance(att, str):
        data_url = att
        filename = f"attachment_{exp_id}_{idx + 1}.jpg"
    else:
        data_url = att.get("url") or ""
        filename = att.get("name") or f"attachment_{exp_id}_{idx + 1}"

    if not data_url.startswith("data:") or "," not in data_url:
        raise HTTPException(status_code=400, detail="ข้อมูลไฟล์แนบไม่ถูกต้อง")

    header, b64_data = data_url.split(",", 1)
    mime = header.split(";")[0].replace("data:", "").strip() or "application/octet-stream"
    try:
        raw = base64.b64decode(b64_data)
    except Exception:
        raise HTTPException(status_code=400, detail="ไม่สามารถถอดรหัสไฟล์แนบได้")

    # Ensure sensible extension if missing
    if "." not in filename:
        ext_map = {
            "image/jpeg": ".jpg",
            "image/png": ".png",
            "image/webp": ".webp",
            "image/gif": ".gif",
            "application/pdf": ".pdf",
        }
        filename += ext_map.get(mime, "")

    disposition = "attachment" if download else "inline"
    ascii_fallback = "".join(c if 32 <= ord(c) < 127 and c not in ('"', '\\') else "_" for c in filename) or "attachment"
    utf8_encoded = quote(filename)
    headers = {
        "Content-Disposition": f'{disposition}; filename="{ascii_fallback}"; filename*=UTF-8\'\'{utf8_encoded}',
        "Cache-Control": "private, max-age=3600",
    }
    return Response(content=raw, media_type=mime, headers=headers)

@app.post("/api/expenses/upload-attachment")
def upload_expense_attachment(file: UploadFile = File(...), current_user: User = Depends(get_current_user)):
    orig_name = file.filename or "attachment"
    ext = os.path.splitext(orig_name)[1].lower()
    image_exts = {".jpg", ".jpeg", ".png", ".webp", ".gif"}
    doc_mime_map = {
        ".pdf": "application/pdf",
        ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        ".xls": "application/vnd.ms-excel",
        ".csv": "text/csv",
        ".doc": "application/msword",
        ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        ".ppt": "application/vnd.ms-powerpoint",
        ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        ".txt": "text/plain",
        ".zip": "application/zip",
        ".rar": "application/x-rar-compressed",
    }
    if ext not in image_exts and ext not in doc_mime_map:
        raise HTTPException(
            status_code=400,
            detail="รูปแบบไฟล์ไม่รองรับ (รองรับรูปภาพ JPG, PNG, WEBP, GIF และไฟล์ PDF, Excel, Word, CSV, TXT, ZIP)"
        )
    try:
        if ext in image_exts:
            data_url = process_uploaded_image(file, max_dimension=1600, quality=82)
            return {
                "success": True,
                "url": data_url,
                "filename": orig_name,
                "content_type": file.content_type or "image/jpeg",
                "is_image": True
            }
        else:
            file.file.seek(0)
            content = file.file.read()
            if len(content) > 10 * 1024 * 1024:
                raise HTTPException(status_code=400, detail="ขนาดไฟล์ต้องไม่เกิน 10 MB ต่อไฟล์")
            mime = doc_mime_map.get(ext) or file.content_type or "application/octet-stream"
            b64 = base64.b64encode(content).decode("utf-8")
            data_url = f"data:{mime};base64,{b64}"
            return {
                "success": True,
                "url": data_url,
                "filename": orig_name,
                "content_type": mime,
                "is_image": False
            }
    except HTTPException:
        raise
    except Exception as err:
        raise HTTPException(status_code=500, detail=f"เกิดข้อผิดพลาดในการอัปโหลดไฟล์: {err}")

@app.post("/api/expenses")
def create_expense(exp_data: ExpenseCreateSchema, request: Request, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    from database import Expense
    import uuid
    
    exp_year = exp_data.date[:4] if exp_data.date and len(exp_data.date) >= 4 else str(datetime.date.today().year)
    v_num = f"TEMP-PV-{exp_year}-{uuid.uuid4().hex[:6]}"
        
    sub_amt = exp_data.subtotal if (exp_data.subtotal and exp_data.subtotal > 0) else exp_data.amount
    net_amt = exp_data.net_amount if (exp_data.net_amount and exp_data.net_amount > 0) else exp_data.amount
    wht_amt = exp_data.withholding_tax_amount or 0.0

    new_exp = Expense()
    new_exp.date = exp_data.date
    new_exp.category = exp_data.category
    new_exp.amount = net_amt
    new_exp.description = exp_data.description or exp_data.pay_to or exp_data.category
    
    # Safe assignments for newly added Payment Voucher columns
    for attr, val in [
        ("voucher_number", v_num),
        ("pay_to", exp_data.pay_to),
        ("address", exp_data.address),
        ("tax_id", exp_data.tax_id),
        ("items_json", exp_data.items_json),
        ("subtotal", sub_amt),
        ("withholding_tax_percent", exp_data.withholding_tax_percent or 0.0),
        ("withholding_tax_amount", wht_amt),
        ("net_amount", net_amt),
        ("payment_method", exp_data.payment_method or "transfer"),
        ("attachments_json", exp_data.attachments_json or "[]"),
        ("note", exp_data.note)
    ]:
        try:
            setattr(new_exp, attr, val)
        except Exception:
            pass

    db.add(new_exp)
    db.flush()
    
    # Resequence payment vouchers chronologically by date
    resequence_expenses(db, exp_year)
    db.commit()
    db.refresh(new_exp)
    
    res_v_num = getattr(new_exp, "voucher_number", None) or f"PV-{new_exp.id:04d}"
    
    create_audit_log(
        db=db,
        action="CREATE_EXPENSE",
        target_type="expense",
        target_id=str(new_exp.id),
        result="success",
        details=json.dumps({"voucher_number": res_v_num, "category": new_exp.category, "net_amount": net_amt, "pay_to": getattr(new_exp, 'pay_to', '')}),
        user=current_user,
        request=request
    )
    
    return {"success": True, "message": "บันทึกใบสำคัญจ่ายสำเร็จ", "expense_id": new_exp.id, "voucher_number": res_v_num}

@app.delete("/api/expenses/{exp_id}")
def delete_expense(exp_id: int, request: Request, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    from database import Expense
    exp = db.query(Expense).filter(Expense.id == exp_id).first()
    if not exp:
        raise HTTPException(status_code=404, detail="ไม่พบรายการรายจ่าย")
    v_num = getattr(exp, "voucher_number", None) or f"PV-{exp.id}"
    cat = exp.category
    amt = exp.amount
    exp_year = exp.date[:4] if exp.date and len(exp.date) >= 4 else str(datetime.date.today().year)
    
    db.delete(exp)
    db.flush()
    # Resequence remaining expenses so numbers run continuously without gaps
    resequence_expenses(db, exp_year)
    db.commit()
    
    create_audit_log(
        db=db,
        action="DELETE_EXPENSE",
        target_type="expense",
        target_id=str(exp_id),
        result="success",
        details=json.dumps({"voucher_number": v_num, "category": cat, "amount": amt}),
        user=current_user,
        request=request
    )
    
    return {"success": True, "message": "ลบรายการรายจ่ายและจัดเรียงเลขที่ใบสำคัญจ่ายใหม่ต่อเนื่องสำเร็จ"}

@app.put("/api/expenses/{exp_id}")
def update_expense(exp_id: int, exp_data: ExpenseCreateSchema, request: Request, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    from database import Expense
    exp = db.query(Expense).filter(Expense.id == exp_id).first()
    if not exp:
        raise HTTPException(status_code=404, detail="ไม่พบรายการรายจ่าย")
        
    sub_amt = exp_data.subtotal if (exp_data.subtotal and exp_data.subtotal > 0) else exp_data.amount
    net_amt = exp_data.net_amount if (exp_data.net_amount and exp_data.net_amount > 0) else exp_data.amount
    wht_amt = exp_data.withholding_tax_amount or 0.0

    exp.date = exp_data.date
    exp.category = exp_data.category
    exp.amount = net_amt
    exp.description = exp_data.description or exp_data.pay_to or exp_data.category
    
    for attr, val in [
        ("pay_to", exp_data.pay_to),
        ("address", exp_data.address),
        ("tax_id", exp_data.tax_id),
        ("items_json", exp_data.items_json),
        ("subtotal", sub_amt),
        ("withholding_tax_percent", exp_data.withholding_tax_percent or 0.0),
        ("withholding_tax_amount", wht_amt),
        ("net_amount", net_amt),
        ("payment_method", exp_data.payment_method or "transfer"),
        ("note", exp_data.note)
    ] + ([("attachments_json", exp_data.attachments_json)] if exp_data.attachments_json is not None else []):
        try:
            setattr(exp, attr, val)
        except Exception:
            pass

    db.flush()
    # Resequence expenses in case date was modified
    exp_year = exp.date[:4] if exp.date and len(exp.date) >= 4 else str(datetime.date.today().year)
    resequence_expenses(db, exp_year)
    db.commit()
    db.refresh(exp)

    v_num = getattr(exp, "voucher_number", None) or f"PV-{exp.id:04d}"
    create_audit_log(
        db=db,
        action="UPDATE_EXPENSE",
        target_type="expense",
        target_id=str(exp.id),
        result="success",
        details=json.dumps({"voucher_number": v_num, "category": exp.category, "net_amount": net_amt, "pay_to": getattr(exp, 'pay_to', '')}),
        user=current_user,
        request=request
    )

    return {"success": True, "message": "อัปเดตข้อมูลใบสำคัญจ่ายสำเร็จ", "expense_id": exp.id, "voucher_number": v_num}

@app.post("/api/expenses/resequence")
def resequence_all_expenses_endpoint(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    try:
        from database import Expense
        resequence_expenses(db)
        db.commit()
        return {"success": True, "message": "จัดเรียงเลขที่ใบสำคัญจ่ายตามวันที่และรันเลขต่อเนื่องเรียบร้อยแล้ว"}
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=f"เกิดข้อผิดพลาดในการจัดเรียงเลขที่ใบสำคัญจ่าย: {e}")

# ----------------- INVENTORY UPGRADE & RESTOCK -----------------
class RestockSchema(BaseModel):
    product_id: int
    quantity: int
    cost_amount: Optional[float] = 0.0
    unit_cost: Optional[float] = None
    date: str

@app.post("/api/products/restock")
def restock_product(restock_data: RestockSchema, request: Request, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    from database import Expense
    prod = db.query(Product).filter(Product.id == restock_data.product_id).first()
    if not prod:
        raise HTTPException(status_code=404, detail="ไม่พบสินค้า")
    
    # Update stock quantity
    old_stock = prod.stock_quantity or 0
    prod.stock_quantity = old_stock + restock_data.quantity
    
    # Calculate cost
    total_cost = float(restock_data.cost_amount or 0.0)
    unit_cost = float(restock_data.unit_cost or 0.0) if restock_data.unit_cost is not None else 0.0
    if total_cost <= 0.0 and unit_cost > 0.0 and restock_data.quantity > 0:
        total_cost = round(unit_cost * restock_data.quantity, 2)
    elif unit_cost <= 0.0 and total_cost > 0.0 and restock_data.quantity > 0:
        unit_cost = round(total_cost / restock_data.quantity, 2)

    # Register as expense only if total_cost > 0
    exp_id = None
    if total_cost > 0.0:
        import uuid
        exp_year = restock_data.date[:4] if restock_data.date and len(restock_data.date) >= 4 else str(datetime.date.today().year)
        v_num = f"TEMP-PV-{exp_year}-{uuid.uuid4().hex[:6]}"
        
        unit_info = f" (ชิ้นละ {unit_cost:,.2f} บ.)" if unit_cost > 0 else ""
        desc = f"ซื้อสินค้าเติมสต็อก: {prod.name} จำนวน {restock_data.quantity} ชิ้น{unit_info}"
        
        items_list = [
            {
                "description": f"{prod.name} (เติมสต็อก)",
                "quantity": restock_data.quantity,
                "unit": "ชิ้น",
                "unit_price": unit_cost,
                "amount": total_cost
            }
        ]
        
        new_exp = Expense()
        new_exp.date = restock_data.date
        new_exp.category = "ซื้อสินค้าเข้าสต็อก"
        new_exp.amount = total_cost
        new_exp.net_amount = total_cost
        new_exp.subtotal = total_cost
        new_exp.description = desc
        
        for attr, val in [
            ("voucher_number", v_num),
            ("pay_to", "ซื้อสินค้าเติมสต็อก"),
            ("items_json", json.dumps(items_list, ensure_ascii=False)),
            ("withholding_tax_amount", 0.0),
            ("withholding_tax_percent", 0.0)
        ]:
            try:
                setattr(new_exp, attr, val)
            except Exception:
                pass
                
        db.add(new_exp)
        db.flush()
        resequence_expenses(db, exp_year)
        db.commit()
        db.refresh(new_exp)
        exp_id = new_exp.id
    else:
        db.commit()
    
    create_audit_log(
        db=db,
        action="UPDATE_STOCK",
        target_type="product",
        target_id=str(prod.id),
        result="success",
        details=json.dumps({
            "product_name": prod.name,
            "added_quantity": restock_data.quantity,
            "new_stock": prod.stock_quantity,
            "cost_amount": total_cost,
            "unit_cost": unit_cost,
            "expense_id": exp_id
        }),
        user=current_user,
        request=request
    )
    
    return {
        "success": True, 
        "message": f"เพิ่มสต็อก {prod.name} จำนวน {restock_data.quantity} ชิ้น เรียบร้อยแล้ว" + (f" (บันทึกรายจ่าย ฿{total_cost:,.2f})" if total_cost > 0 else ""),
        "new_stock": prod.stock_quantity,
        "expense_id": exp_id
    }

# ----------------- PAYMENT SLIP & IMAGE UPLOAD (PERSISTENT CLOUD & DB SAFE) -----------------
@app.post("/api/documents/upload-slip")
def upload_payment_slip(file: UploadFile = File(...), current_user: User = Depends(get_current_user)):
    ext = os.path.splitext(file.filename or "")[1].lower()
    if ext not in [".jpg", ".jpeg", ".png", ".webp", ".pdf"]:
        raise HTTPException(status_code=400, detail="รูปแบบไฟล์ไม่รองรับ (รองรับเฉพาะ JPG, PNG, WEBP, PDF)")
        
    try:
        if ext == ".pdf":
            file.file.seek(0)
            content = file.file.read()
            b64_str = base64.b64encode(content).decode("utf-8")
            data_url = f"data:application/pdf;base64,{b64_str}"
        else:
            data_url = process_uploaded_image(file, max_dimension=1200, quality=82)
        return {"success": True, "filename": "persistent_payment_slip", "url": data_url}
    except Exception as err:
        raise HTTPException(status_code=500, detail=f"เกิดข้อผิดพลาดในการประมวลผลสลิป: {err}")

@app.post("/api/branches/upload-image")
def upload_branch_image(file: UploadFile = File(...), current_user: User = Depends(get_current_user)):
    ext = os.path.splitext(file.filename or "")[1].lower()
    if ext not in [".jpg", ".jpeg", ".png", ".webp"]:
        raise HTTPException(status_code=400, detail="รูปแบบไฟล์ไม่รองรับ (รองรับเฉพาะ JPG, PNG, WEBP)")
        
    try:
        data_url = process_uploaded_image(file, max_dimension=1200, quality=82)
        return {"success": True, "filename": "persistent_branch_image", "url": data_url}
    except Exception as err:
        raise HTTPException(status_code=500, detail=f"เกิดข้อผิดพลาดในการประมวลผลรูปภาพสาขา: {err}")

@app.post("/api/products/upload-image")
def upload_product_image(file: UploadFile = File(...), current_user: User = Depends(get_current_user)):
    ext = os.path.splitext(file.filename or "")[1].lower()
    if ext not in [".jpg", ".jpeg", ".png", ".webp"]:
        raise HTTPException(status_code=400, detail="รูปแบบไฟล์ไม่รองรับ (รองรับเฉพาะ JPG, PNG, WEBP)")
        
    try:
        data_url = process_uploaded_image(file, max_dimension=1000, quality=82)
        return {"success": True, "filename": "persistent_product_image", "url": data_url}
    except Exception as err:
        raise HTTPException(status_code=500, detail=f"เกิดข้อผิดพลาดในการประมวลผลรูปภาพสินค้า: {err}")

@app.post("/api/admin/banners/upload-image")
def upload_banner_image(file: UploadFile = File(...), current_user: User = Depends(get_current_user)):
    ext = os.path.splitext(file.filename or "")[1].lower()
    if ext not in [".jpg", ".jpeg", ".png", ".webp"]:
        raise HTTPException(status_code=400, detail="รูปแบบไฟล์ไม่รองรับ (รองรับเฉพาะ JPG, PNG, WEBP)")
        
    try:
        data_url = process_uploaded_image(file, max_dimension=1920, quality=82)
        return {"success": True, "filename": "persistent_banner_image", "url": data_url}
    except Exception as err:
        raise HTTPException(status_code=500, detail=f"เกิดข้อผิดพลาดในการประมวลผลรูปภาพแบนเนอร์: {err}")

@app.post("/api/videos/upload-thumbnail")
def upload_video_thumbnail(file: UploadFile = File(...), current_user: User = Depends(get_current_user)):
    ext = os.path.splitext(file.filename or "")[1].lower()
    if ext not in [".jpg", ".jpeg", ".png", ".webp"]:
        raise HTTPException(status_code=400, detail="รูปแบบไฟล์ไม่รองรับ (รองรับเฉพาะ JPG, PNG, WEBP)")
        
    try:
        data_url = process_uploaded_image(file, max_dimension=900, quality=82)
        return {"success": True, "filename": "persistent_video_thumbnail", "url": data_url}
    except Exception as err:
        raise HTTPException(status_code=500, detail=f"เกิดข้อผิดพลาดในการประมวลผลรูปภาพหน้าปกคลิป: {err}")

# ----------------- SHARE ROUTE -----------------
@app.get("/share/invoice/{doc_id}", response_class=HTMLResponse)
def share_invoice(doc_id: int, request: Request, db: Session = Depends(get_db)):
    doc = db.query(Document).filter(Document.id == doc_id).first()
    if not doc:
        raise HTTPException(status_code=404, detail="ไม่พบเอกสาร")
        
    doc.vat_amount = 0.0
    doc.total_amount_after_vat = doc.total_amount_before_vat
    doc.total_amount_text = bahttext(doc.total_amount_before_vat)
    
    if not getattr(doc, "signature_url", None):
        creator = db.query(User).filter(User.id == doc.created_by_user_id).first() if doc.created_by_user_id else None
        if not creator and doc.received_by:
            creator = db.query(User).filter(User.fullname == doc.received_by.strip()).first()
        if creator and creator.signature_url:
            doc.signature_url = creator.signature_url
    
    items = sorted(doc.items, key=lambda x: x.item_index)
    display_items = []
    for item in items:
        display_items.append(item)
        
    padding_count = max(0, 8 - len(display_items))
    padding_rows = range(padding_count)
    
    return templates.TemplateResponse(
        request=request,
        name="print.html",
        context={
            "doc": doc,
            "items": display_items,
            "padding_rows": padding_rows,
            "share_mode": True
        }
    )

# ----------------- PRINT ROUTE -----------------
@app.get("/print/summary/list", response_class=HTMLResponse)
def print_documents_summary_list(
    request: Request,
    query: Optional[str] = None,
    year: Optional[str] = None,
    month: Optional[str] = None,
    start_month: Optional[str] = None,
    end_month: Optional[str] = None,
    payment_method: Optional[str] = None,
    ids: Optional[str] = None,
    sort: Optional[str] = "desc",
    db: Session = Depends(get_db),
    current_user: Optional[User] = Depends(get_current_user_from_cookie)
):
    if not current_user:
        return RedirectResponse(url="/login", status_code=status.HTTP_303_SEE_OTHER)
    try:
        stmt = db.query(Document).options(joinedload(Document.items))
        filter_parts = []
        months_th = ['ม.ค.', 'ก.พ.', 'มี.ค.', 'เม.ย.', 'พ.ค.', 'มิ.ย.', 'ก.ค.', 'ส.ค.', 'ก.ย.', 'ต.ค.', 'พ.ย.', 'ธ.ค.']

        # If specific IDs are selected by user
        if ids and ids.strip():
            id_list = [int(x.strip()) for x in ids.split(',') if x.strip().isdigit()]
            if id_list:
                stmt = stmt.filter(Document.id.in_(id_list))
                filter_parts.append(f"รายการที่เลือกเฉพาะ ({len(id_list)} รายการ)")
        else:
            s_m = start_month or month
            e_m = end_month or s_m
            if s_m and s_m.strip() and s_m.strip() != "ALL":
                try:
                    s_val = int(s_m.strip())
                    e_val = int(e_m.strip()) if (e_m and e_m.strip() and e_m.strip() != "ALL") else s_val
                    if s_val > e_val:
                        s_val, e_val = e_val, s_val
                    allowed_months = [f"{m:02d}" for m in range(s_val, e_val + 1)]
                    
                    if year and year.strip() and year.strip() != "ALL":
                        stmt = stmt.filter(or_(*[Document.date.like(f"{year.strip()}-{m}-%") for m in allowed_months]))
                    else:
                        stmt = stmt.filter(or_(*[Document.date.like(f"%-{m}-%") for m in allowed_months]))
                        
                    if s_val == e_val:
                        filter_parts.append(f"เดือน {months_th[s_val - 1]} ({s_val:02d})")
                    else:
                        filter_parts.append(f"ช่วงเดือน {months_th[s_val - 1]} - {months_th[e_val - 1]}")
                except ValueError:
                    pass
            elif year and year.strip() and year.strip() != "ALL":
                stmt = stmt.filter(Document.date.like(f"{year.strip()}-%"))
                
            if year and year.strip() and year.strip() != "ALL": 
                filter_parts.insert(0, f"ปี {year.strip()}")

            if payment_method and payment_method.strip() and payment_method.strip() != "ALL":
                stmt = stmt.filter(Document.payment_method == payment_method.strip())
                pm = payment_method.strip()
                pm_th = "เงินสด" if pm == "CASH" else "โอนเงิน" if pm == "TRANSFER" else "เช็ค" if pm == "CHEQUE" else pm
                filter_parts.append(f"วิธีชำระเงิน: {pm_th}")
                
            if query and query.strip():
                q_clean = query.strip().lower()
                stmt = stmt.filter(or_(
                    Document.document_number.like(f"%{query.strip()}%"),
                    Document.customer_name.like(f"%{query.strip()}%")
                ))
                filter_parts.append(f"คำค้นหา: '{query.strip()}'")

        raw_documents = stmt.all()
        
        # Filter by query string if provided
        if query and query.strip():
            q_clean = query.strip().lower()
            raw_documents = [
                d for d in raw_documents 
                if q_clean in (d.document_number or "").lower() or q_clean in (d.customer_name or "").lower()
            ]
            
        # Sort documents sequentially by document number (0001, 0002, 0003, ...)
        def doc_sort_key(d):
            doc_num = d.document_number or ""
            m = re.search(r'(\d+)$', doc_num)
            if m:
                prefix = doc_num[:m.start()]
                return (prefix, int(m.group(1)))
            return (doc_num, 0)
            
        raw_documents = sorted(raw_documents, key=doc_sort_key, reverse=(sort != "asc"))
            
        # Format dates & build safe dictionary list
        months_th = ['ม.ค.', 'ก.พ.', 'มี.ค.', 'เม.ย.', 'พ.ค.', 'มิ.ย.', 'ก.ค.', 'ส.ค.', 'ก.ย.', 'ต.ค.', 'พ.ย.', 'ธ.ค.']
        doc_list = []
        total_sum = 0.0

        for doc in raw_documents:
            amt = float(doc.total_amount_before_vat or doc.total_amount_after_vat or 0.0)
            total_sum += amt
            
            formatted_date = "-"
            if doc.date:
                try:
                    parts = str(doc.date).split('T')[0].split('-')
                    if len(parts) == 3:
                        y = int(parts[0]) + 543
                        m = int(parts[1])
                        d = int(parts[2])
                        if 1 <= m <= 12:
                            formatted_date = f"{d} {months_th[m-1]} {y}"
                        else:
                            formatted_date = str(doc.date)
                    else:
                        formatted_date = str(doc.date)
                except Exception:
                    formatted_date = str(doc.date)

            items_list = []
            for it in (doc.items or []):
                qty = it.quantity if it.quantity is not None else 1
                if isinstance(qty, float) and qty == int(qty):
                    qty = int(qty)
                items_list.append({
                    "description": it.description or "-",
                    "quantity": qty
                })

            doc_list.append({
                "document_number": doc.document_number or "-",
                "formatted_date": formatted_date,
                "customer_name": doc.customer_name or "-",
                "items_list": items_list,
                "total_amount_after_vat": amt,
                "payment_method": doc.payment_method or "CASH",
                "created_by_username": doc.created_by_username or "-"
            })

        # Aggregate products / items / courses breakdown
        product_summary = {}
        total_units_sold = 0
        for doc in raw_documents:
            for it in (doc.items or []):
                name = (it.description or "").strip()
                if not name:
                    continue
                qty = it.quantity if it.quantity is not None else 1
                try:
                    qty = float(qty)
                except (ValueError, TypeError):
                    qty = 1.0
                price = float(it.unit_price or 0.0)
                amount = float(getattr(it, 'total_amount', None) or (qty * price))
                
                if name not in product_summary:
                    product_summary[name] = {
                        "name": name,
                        "quantity": 0,
                        "amount": 0.0
                    }
                product_summary[name]["quantity"] += qty
                product_summary[name]["amount"] += amount
                total_units_sold += qty

        product_summary_list = sorted(list(product_summary.values()), key=lambda x: x["quantity"], reverse=True)
        for p in product_summary_list:
            if p["quantity"] == int(p["quantity"]):
                p["quantity"] = int(p["quantity"])
        if total_units_sold == int(total_units_sold):
            total_units_sold = int(total_units_sold)

        # Thai Date Today
        today = datetime.date.today()
        print_date = f"{today.day} {months_th[today.month - 1]} {today.year + 543}"
        
        filter_desc = " | ".join(filter_parts) if filter_parts else "ทั้งหมด"

        return templates.TemplateResponse(
            request=request,
            name="print_documents_list.html",
            context={
                "documents": doc_list,
                "total_amount_sum": total_sum,
                "print_date": print_date,
                "filter_desc": filter_desc,
                "product_summary_list": product_summary_list,
                "total_units_sold": total_units_sold
            }
        )
    except Exception as e:
        print(f"Error rendering print_documents_list: {e}")
        raise HTTPException(status_code=500, detail="เกิดข้อผิดพลาดในการโหลดรายงานเอกสาร")

@app.get("/print/expenses/summary/list", response_class=HTMLResponse)
def print_expenses_summary_list(
    request: Request,
    year: Optional[str] = None,
    month: Optional[str] = None,
    category: Optional[str] = None,
    payment_method: Optional[str] = None,
    sort: Optional[str] = "desc",
    db: Session = Depends(get_db),
    current_user: Optional[User] = Depends(get_current_user_from_cookie)
):
    if not current_user:
        return RedirectResponse(url="/login", status_code=status.HTTP_303_SEE_OTHER)
    try:
        from database import Expense
        stmt = db.query(Expense)
        
        if year and year.strip() and year != "ALL":
            if month and month.strip() and month != "ALL":
                try:
                    pattern = f"{year.strip()}-{int(month.strip()):02d}-%"
                except ValueError:
                    pattern = f"{year.strip()}-%"
            else:
                pattern = f"{year.strip()}-%"
            stmt = stmt.filter(Expense.date.like(pattern))
        elif month and month.strip() and month != "ALL":
            try:
                pattern = f"%-{int(month.strip()):02d}-%"
                stmt = stmt.filter(Expense.date.like(pattern))
            except ValueError:
                pass
                
        if category and category.strip() and category != "ALL":
            stmt = stmt.filter(Expense.category == category.strip())

        if payment_method and payment_method.strip() and payment_method != "ALL":
            pm_val = payment_method.strip().lower()
            if pm_val == "cash":
                stmt = stmt.filter(Expense.payment_method == "cash")
            elif pm_val == "transfer":
                stmt = stmt.filter(or_(Expense.payment_method == "transfer", Expense.payment_method == None, Expense.payment_method == ""))
            
        raw_expenses = stmt.all()
        
        # Sort expenses sequentially by voucher number
        import re
        def exp_sort_key(e):
            v_num = e.voucher_number or ""
            m = re.search(r'(\d+)$', v_num)
            if m:
                prefix = v_num[:m.start()]
                return (prefix, int(m.group(1)))
            return (e.date or "", e.id or 0)
            
        raw_expenses = sorted(raw_expenses, key=exp_sort_key, reverse=(sort != "asc"))
        
        months_th = ['ม.ค.', 'ก.พ.', 'มี.ค.', 'เม.ย.', 'พ.ค.', 'มิ.ย.', 'ก.ค.', 'ส.ค.', 'ก.ย.', 'ต.ค.', 'พ.ย.', 'ธ.ค.']
        exp_list = []
        total_sum = 0.0

        for exp in raw_expenses:
            amt = float(exp.net_amount or exp.amount or 0.0)
            total_sum += amt
            
            formatted_date = "-"
            if exp.date:
                try:
                    parts = str(exp.date).split('T')[0].split('-')
                    if len(parts) == 3:
                        y = int(parts[0]) + 543
                        m = int(parts[1])
                        d = int(parts[2])
                        if 1 <= m <= 12:
                            formatted_date = f"{d} {months_th[m-1]} {y}"
                        else:
                            formatted_date = str(exp.date)
                    else:
                        formatted_date = str(exp.date)
                except Exception:
                    formatted_date = str(exp.date)

            exp_list.append({
                "voucher_number": exp.voucher_number or f"PV-{str(exp.id).zfill(4)}",
                "formatted_date": formatted_date,
                "category": exp.category or "ทั่วไป",
                "pay_to": exp.pay_to or "-",
                "description": exp.description or exp.pay_to or "-",
                "amount": amt
            })

        # Thai Date Today
        today = datetime.date.today()
        print_date = f"{today.day} {months_th[today.month - 1]} {today.year + 543}"
        
        filter_parts = []
        if year and year.strip() and year != "ALL":
            try:
                th_year = int(year.strip()) + 543
                filter_parts.append(f"ปี {th_year} ({year.strip()})")
            except ValueError:
                filter_parts.append(f"ปี {year.strip()}")
        if month and month.strip() and month != "ALL":
            try:
                m_int = int(month.strip())
                if 1 <= m_int <= 12:
                    months_full = ['มกราคม', 'กุมภาพันธ์', 'มีนาคม', 'เมษายน', 'พฤษภาคม', 'มิถุนายน', 'กรกฎาคม', 'สิงหาคม', 'กันยายน', 'ตุลาคม', 'พฤศจิกายน', 'ธันวาคม']
                    filter_parts.append(f"เดือน {months_full[m_int-1]}")
                else:
                    filter_parts.append(f"เดือน {month.strip()}")
            except ValueError:
                filter_parts.append(f"เดือน {month.strip()}")
        if category and category.strip() and category != "ALL":
            filter_parts.append(f"หมวดหมู่: {category.strip()}")
            
        filter_desc = " | ".join(filter_parts) if filter_parts else "ทั้งหมด (ALL)"

        return templates.TemplateResponse(
            request=request,
            name="print_expenses_list.html",
            context={
                "expenses": exp_list,
                "total_amount_sum": total_sum,
                "print_date": print_date,
                "filter_desc": filter_desc
            }
        )
    except Exception as e:
        print(f"Error rendering print_expenses_list: {e}")
        raise HTTPException(status_code=500, detail="เกิดข้อผิดพลาดในการโหลดรายงานรายจ่าย")

@app.get("/print/monthly-account", response_class=HTMLResponse)
@app.get("/api/reports/print-summary", response_class=HTMLResponse)
def print_monthly_account_summary(
    request: Request,
    year: Optional[str] = None,
    month: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user: Optional[User] = Depends(get_current_user_from_cookie)
):
    if not current_user:
        return RedirectResponse(url="/login", status_code=status.HTTP_303_SEE_OTHER)
    try:
        now = datetime.date.today()
        target_year = year.strip() if (year and year.strip()) else str(now.year)
        
        # Fast bulk aggregation for 12 months (Jan - Dec)
        year_pattern = f"{target_year}-%"
        year_docs = db.query(Document.date, Document.total_amount_after_vat, Document.vat_amount).filter(
            Document.date.like(year_pattern)
        ).all()
        
        months_th = ["มกราคม", "กุมภาพันธ์", "มีนาคม", "เมษายน", "พฤษภาคม", "มิถุนายน", "กรกฎาคม", "สิงหาคม", "กันยายน", "ตุลาคม", "พฤศจิกายน", "ธันวาคม"]
        monthly_stats = {m: {"sales": 0.0, "vat": 0.0, "count": 0, "expense": 0.0} for m in range(1, 13)}
        
        total_docs_count = 0
        total_vat_sum = 0.0
        total_sales_sum = 0.0
        
        for doc_date, sales, vat in year_docs:
            if doc_date and len(doc_date) >= 7:
                try:
                    m = int(doc_date.split("-")[1])
                    if 1 <= m <= 12:
                        s_val = float(sales or 0.0)
                        v_val = float(vat or 0.0)
                        monthly_stats[m]["sales"] += s_val
                        monthly_stats[m]["vat"] += v_val
                        monthly_stats[m]["count"] += 1
                        
                        total_docs_count += 1
                        total_vat_sum += v_val
                        total_sales_sum += s_val
                except Exception:
                    pass

        # Query expenses per month
        year_expenses = db.query(Expense.date, Expense.amount).filter(Expense.date.like(year_pattern)).all()
        for exp_date, exp_amt in year_expenses:
            if exp_date and len(exp_date) >= 7:
                try:
                    m = int(exp_date.split("-")[1])
                    if 1 <= m <= 12:
                        monthly_stats[m]["expense"] += float(exp_amt or 0.0)
                except Exception:
                    pass

        months_list = []
        for m in range(1, 13):
            s_val = monthly_stats[m]["sales"]
            e_val = monthly_stats[m]["expense"]
            months_list.append({
                "month_num": m,
                "month_name": months_th[m-1],
                "count": monthly_stats[m]["count"],
                "vat": monthly_stats[m]["vat"],
                "sales": s_val,
                "expense": e_val,
                "net": s_val - e_val
            })
            
        # Total Expenses for target_year
        exp_sum = db.query(func.sum(Expense.amount)).filter(Expense.date.like(year_pattern)).scalar()
        total_expenses = float(exp_sum) if exp_sum else 0.0
        net_profit = total_sales_sum - total_expenses

        # Thai Date Today
        print_date = f"{now.day} {months_th[now.month - 1]} {now.year + 543}"
        target_year_th = int(target_year) + 543 if target_year.isdigit() else target_year

        return templates.TemplateResponse(
            request=request,
            name="print_summary.html",
            context={
                "target_year": target_year,
                "target_year_th": target_year_th,
                "months_data": months_list,
                "total_docs_count": total_docs_count,
                "total_vat_sum": total_vat_sum,
                "total_sales_sum": total_sales_sum,
                "total_expenses": total_expenses,
                "net_profit": net_profit,
                "print_date": print_date
            }
        )
    except Exception as e:
        print(f"Error rendering print_summary: {e}")
        raise HTTPException(status_code=500, detail="เกิดข้อผิดพลาดในการโหลดรายงานประจำปี")

@app.get("/print/documents/batch", response_class=HTMLResponse)
def print_documents_batch(
    request: Request,
    ids: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user: Optional[User] = Depends(get_current_user_from_cookie)
):
    if not current_user:
        return RedirectResponse(url="/login", status_code=status.HTTP_303_SEE_OTHER)

    id_list = []
    if ids:
        for x in ids.split(','):
            x = x.strip()
            if x.isdigit():
                id_list.append(int(x))

    if not id_list:
        raise HTTPException(status_code=400, detail="กรุณาระบุเลขประจำตัวเอกสาร (ids) อย่างน้อย 1 รายการ")

    raw_docs = db.query(Document).filter(Document.id.in_(id_list)).all()
    doc_map = {d.id: d for d in raw_docs}
    docs = [doc_map[did] for did in id_list if did in doc_map]

    if not docs:
        raise HTTPException(status_code=404, detail="ไม่พบเอกสารที่ระบุ")

    for doc in docs:
        doc.vat_amount = 0.0
        doc.total_amount_after_vat = doc.total_amount_before_vat
        doc.total_amount_text = bahttext(doc.total_amount_before_vat)

        if not getattr(doc, "signature_url", None):
            creator = db.query(User).filter(User.id == doc.created_by_user_id).first() if doc.created_by_user_id else None
            if not creator and doc.received_by:
                creator = db.query(User).filter(User.fullname == doc.received_by.strip()).first()
            if creator and creator.signature_url:
                doc.signature_url = creator.signature_url

        setattr(doc, "sorted_items", sorted(doc.items, key=lambda x: x.item_index))

    # Group into pages of 2 receipts per A4 sheet (top & bottom)
    pages = []
    for i in range(0, len(docs), 2):
        pages.append({
            "top": docs[i],
            "bottom": docs[i + 1] if i + 1 < len(docs) else None
        })

    return templates.TemplateResponse(
        request=request,
        name="print_batch.html",
        context={
            "pages": pages,
            "total_docs": len(docs),
            "user": current_user
        }
    )

@app.get("/print/{doc_id}", response_class=HTMLResponse)
def print_invoice(doc_id: int, request: Request, db: Session = Depends(get_db), current_user: Optional[User] = Depends(get_current_user_from_cookie)):
    if not current_user:
        return RedirectResponse(url="/login", status_code=status.HTTP_303_SEE_OTHER)
    doc = db.query(Document).filter(Document.id == doc_id).first()
    if not doc:
        raise HTTPException(status_code=404, detail="ไม่พบเอกสารที่ต้องการพิมพ์")
        
    doc.vat_amount = 0.0
    doc.total_amount_after_vat = doc.total_amount_before_vat
    doc.total_amount_text = bahttext(doc.total_amount_before_vat)
    
    if not getattr(doc, "signature_url", None):
        creator = db.query(User).filter(User.id == doc.created_by_user_id).first() if doc.created_by_user_id else None
        if not creator and doc.received_by:
            creator = db.query(User).filter(User.fullname == doc.received_by.strip()).first()
        if creator and creator.signature_url:
            doc.signature_url = creator.signature_url
    
    # Sort items
    items = sorted(doc.items, key=lambda x: x.item_index)
    
    # Pad items to at least 8 rows for standard invoice look
    display_items = []
    for item in items:
        display_items.append(item)
        
    # Calculate padding rows
    padding_count = max(0, 8 - len(display_items))
    padding_rows = range(padding_count)
    
    return templates.TemplateResponse(
        request=request,
        name="print.html",
        context={
            "doc": doc,
            "items": display_items,
            "padding_rows": padding_rows
        }
    )


@app.get("/print/shipping/{doc_id}", response_class=HTMLResponse)
def print_shipping_label(doc_id: int, request: Request, db: Session = Depends(get_db), current_user: Optional[User] = Depends(get_current_user_from_cookie)):
    if not current_user:
        return RedirectResponse(url="/login", status_code=status.HTTP_303_SEE_OTHER)
    doc = db.query(Document).filter(Document.id == doc_id).first()
    if not doc:
        raise HTTPException(status_code=404, detail="ไม่พบเอกสาร")
    return templates.TemplateResponse(
        request=request,
        name="shipping_label.html",
        context={
            "doc": doc
        }
    )

@app.get("/print/expenses/batch", response_class=HTMLResponse)
def print_expenses_batch(
    request: Request,
    ids: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user: Optional[User] = Depends(get_current_user_from_cookie)
):
    if not current_user:
        return RedirectResponse(url="/login", status_code=status.HTTP_303_SEE_OTHER)
    import json
    from database import Expense
    
    id_list = []
    if ids:
        for x in ids.split(','):
            x = x.strip()
            if x.isdigit():
                id_list.append(int(x))
                
    if not id_list:
        raise HTTPException(status_code=400, detail="กรุณาระบุเลขประจำตัวใบสำคัญจ่าย (ids) อย่างน้อย 1 รายการ")
        
    # Fetch expenses while preserving requested order
    raw_expenses = db.query(Expense).filter(Expense.id.in_(id_list)).all()
    exp_map = {e.id: e for e in raw_expenses}
    expenses = [exp_map[eid] for eid in id_list if eid in exp_map]
    
    if not expenses:
        raise HTTPException(status_code=404, detail="ไม่พบข้อมูลใบสำคัญจ่ายที่ระบุ")
        
    months_th = ['ม.ค.', 'ก.พ.', 'มี.ค.', 'เม.ย.', 'พ.ค.', 'มิ.ย.', 'ก.ค.', 'ส.ค.', 'ก.ย.', 'ต.ค.', 'พ.ย.', 'ธ.ค.']
    for exp in expenses:
        items = []
        if exp.items_json:
            try:
                items = json.loads(exp.items_json)
            except Exception:
                items = []
        setattr(exp, "items", items)
        
        formatted_date = str(exp.date)
        if exp.date:
            try:
                parts = str(exp.date).split('T')[0].split('-')
                if len(parts) == 3:
                    y = int(parts[0]) + 543
                    m = int(parts[1])
                    d = int(parts[2])
                    if 1 <= m <= 12:
                        formatted_date = f"{d} {months_th[m-1]} {y}"
            except Exception:
                pass
        setattr(exp, "formatted_date", formatted_date)
        
    # Group into pages of 2 vouchers per A4 sheet (top & bottom)
    pages = []
    for i in range(0, len(expenses), 2):
        top_exp = expenses[i]
        bottom_exp = expenses[i+1] if i + 1 < len(expenses) else None
        pages.append({
            "top": top_exp,
            "bottom": bottom_exp
        })
        
    return templates.TemplateResponse(
        request=request,
        name="print_voucher_batch.html",
        context={
            "pages": pages,
            "total_expenses": len(expenses),
            "user": current_user
        }
    )

@app.get("/print/expense/{exp_id}", response_class=HTMLResponse)
def print_expense_voucher(exp_id: int, request: Request, db: Session = Depends(get_db), current_user: Optional[User] = Depends(get_current_user_from_cookie)):
    if not current_user:
        return RedirectResponse(url="/login", status_code=status.HTTP_303_SEE_OTHER)
    import json
    from database import Expense
    exp = db.query(Expense).filter(Expense.id == exp_id).first()
    if not exp:
        raise HTTPException(status_code=404, detail="ไม่พบใบสำคัญจ่ายที่ระบุ")
        
    items = []
    if exp.items_json:
        try:
            items = json.loads(exp.items_json)
        except Exception:
            items = []
            
    months_th = ['ม.ค.', 'ก.พ.', 'มี.ค.', 'เม.ย.', 'พ.ค.', 'มิ.ย.', 'ก.ค.', 'ส.ค.', 'ก.ย.', 'ต.ค.', 'พ.ย.', 'ธ.ค.']
    formatted_date = str(exp.date)
    if exp.date:
        try:
            parts = str(exp.date).split('T')[0].split('-')
            if len(parts) == 3:
                y = int(parts[0]) + 543
                m = int(parts[1])
                d = int(parts[2])
                if 1 <= m <= 12:
                    formatted_date = f"{d} {months_th[m-1]} {y}"
        except Exception:
            pass

    setattr(exp, "formatted_date", formatted_date)
    
    padding_count = max(0, 8 - (len(items) if items else 1))
    padding_rows = range(padding_count)

    return templates.TemplateResponse(
        request=request,
        name="print_voucher.html",
        context={
            "exp": exp,
            "items": items,
            "padding_rows": padding_rows,
            "user": current_user
        }
    )

# ----------------- VIDEO COURSES API -----------------
class VideoCourseSchema(BaseModel):
    title: str
    category: str = "ทั่วไป"
    video_url: str
    thumbnail_url: Optional[str] = None
    description: Optional[str] = None
    instructor: Optional[str] = "กัวซา เฮ้าส์"
    duration: Optional[str] = None

def convert_to_embed_url(url: str) -> str:
    if not url:
        return ""
    url = url.strip()
    
    # 1. YouTube Shorts: youtube.com/shorts/VIDEO_ID or youtu.be/shorts/VIDEO_ID
    if "youtube.com/shorts/" in url:
        v_id = url.split("shorts/")[1].split("?")[0].split("/")[0]
        return f"https://www.youtube.com/embed/{v_id}"
    elif "youtu.be/shorts/" in url:
        v_id = url.split("shorts/")[1].split("?")[0].split("/")[0]
        return f"https://www.youtube.com/embed/{v_id}"
        
    # 2. Standard YouTube: watch?v= or youtu.be/ or embed/
    elif "youtube.com/watch" in url and "v=" in url:
        v_id = url.split("v=")[1].split("&")[0].split("?")[0]
        return f"https://www.youtube.com/embed/{v_id}"
    elif "youtu.be/" in url:
        v_id = url.split("youtu.be/")[1].split("?")[0].split("/")[0]
        return f"https://www.youtube.com/embed/{v_id}"
    elif "youtube.com/embed/" in url:
        return url
        
    # 3. TikTok: tiktok.com/@username/video/VIDEO_ID or vt.tiktok.com/...
    elif "tiktok.com" in url:
        if "/video/" in url:
            match = re.search(r'/video/(\d+)', url)
            if match:
                return f"https://www.tiktok.com/player/v1/{match.group(1)}"
        elif "/player/v1/" in url:
            return url
        elif "/embed/v2/" in url or "/embed/" in url:
            match = re.search(r'/(?:embed/v2|embed)/(\d+)', url)
            if match:
                return f"https://www.tiktok.com/player/v1/{match.group(1)}"
            return url
        elif "vt.tiktok.com" in url or "vm.tiktok.com" in url or "/t/" in url:
            import urllib.request, ssl
            try:
                ctx = ssl.create_default_context()
                ctx.check_hostname = False
                ctx.verify_mode = ssl.CERT_NONE
                req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"})
                with urllib.request.urlopen(req, context=ctx, timeout=4) as resp:
                    final_url = resp.geturl()
                    match = re.search(r'/video/(\d+)', final_url)
                    if match:
                        return f"https://www.tiktok.com/player/v1/{match.group(1)}"
            except Exception:
                pass
                
    # 4. Google Drive
    elif "drive.google.com/file/d/" in url:
        f_id = url.split("drive.google.com/file/d/")[1].split("/")[0]
        return f"https://drive.google.com/file/d/{f_id}/preview"
        
    # 5. Direct MP4 / WebM video file
    elif re.search(r'\.(mp4|webm|ogg|mov)(\?.*)?$', url, re.IGNORECASE):
        return url
        
    return url

def _download_thumbnail_as_data_uri(img_url: str, referer: str = "") -> str:
    """Download a remote thumbnail image and return a persistent compressed data URI so signed CDN links never expire."""
    if not img_url or not img_url.startswith("http"):
        return ""
    import urllib.request, ssl
    try:
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        headers = {
            "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
            "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
        }
        if referer:
            headers["Referer"] = referer
        req = urllib.request.Request(img_url, headers=headers)
        with urllib.request.urlopen(req, context=ctx, timeout=8) as resp:
            raw = resp.read()
            ctype = (resp.headers.get("Content-Type") or "image/jpeg").split(";")[0].strip().lower()
            if not raw or len(raw) < 200:
                return ""
            if not ctype.startswith("image/"):
                ctype = "image/jpeg"
            # Compress large images to keep DB fast & lightweight
            if Image is not None and len(raw) > 250 * 1024:
                try:
                    img = Image.open(io.BytesIO(raw))
                    if img.mode in ("RGBA", "P"):
                        img = img.convert("RGB")
                    img.thumbnail((800, 800), Image.Resampling.LANCZOS)
                    out = io.BytesIO()
                    img.save(out, format="JPEG", quality=82, optimize=True)
                    raw = out.getvalue()
                    ctype = "image/jpeg"
                except Exception:
                    pass
            b64 = base64.b64encode(raw).decode("utf-8")
            return f"data:{ctype};base64,{b64}"
    except Exception:
        return ""

def fetch_video_metadata(video_url: str) -> dict:
    meta = {"thumbnail_url": "", "title": ""}
    if not video_url:
        return meta
    video_url = video_url.strip()
    
    # 1. YouTube & YouTube Shorts thumbnail
    yt_match = re.search(r'(?:youtube\.com\/(?:watch\?v=|shorts\/|embed\/)|youtu\.be\/(?:shorts\/)?)([^?&/]+)', video_url)
    if yt_match:
        vid = yt_match.group(1)
        meta["thumbnail_url"] = f"https://img.youtube.com/vi/{vid}/hqdefault.jpg"
        return meta
        
    # 2. TikTok thumbnail & title (HTML rehydration JSON + oEmbed fallback)
    if "tiktok.com" in video_url:
        import urllib.request, urllib.parse, ssl, json
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        chrome_headers = {
            "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
            "Accept-Language": "en-US,en;q=0.9",
        }
        target_url = video_url
        try:
            if "vt.tiktok.com" in target_url or "vm.tiktok.com" in target_url or "/t/" in target_url:
                r_req = urllib.request.Request(target_url, headers=chrome_headers)
                with urllib.request.urlopen(r_req, context=ctx, timeout=6) as r_resp:
                    target_url = r_resp.geturl()
        except Exception:
            pass
        clean_url = target_url.split("?")[0]
        cover_url = ""

        # Primary: Parse TikTok page HTML (__UNIVERSAL_DATA_FOR_REHYDRATION__)
        try:
            page_req = urllib.request.Request(clean_url, headers=chrome_headers)
            with urllib.request.urlopen(page_req, context=ctx, timeout=8) as resp:
                html = resp.read().decode("utf-8", errors="ignore")
            m = re.search(r'<script[^>]+id="__UNIVERSAL_DATA_FOR_REHYDRATION__"[^>]*>(.*?)</script>', html, re.S)
            if m:
                udata = json.loads(m.group(1))
                scope = udata.get("__DEFAULT_SCOPE__", {})
                item = scope.get("webapp.video-detail", {}).get("itemInfo", {}).get("itemStruct", {})
                video_obj = item.get("video", {})
                cover_url = video_obj.get("originCover") or video_obj.get("cover") or video_obj.get("dynamicCover") or ""
                if item.get("desc"):
                    meta["title"] = item.get("desc", "").strip()
            if not cover_url:
                og_m = re.search(r'property="og:image"[^>]*content="([^"]+)"', html)
                if og_m:
                    cover_url = og_m.group(1)
            if not cover_url:
                cov_m = re.search(r'"(?:originCover|cover)"\s*:\s*"(https?:[^"]+)"', html)
                if cov_m:
                    cover_url = cov_m.group(1).replace("\\u002F", "/").replace("\\/", "/")
        except Exception:
            pass

        # Fallback 1: Public TikTok metadata API (works reliably from datacenter/VPS IPs)
        if not cover_url or not meta["title"]:
            try:
                tikwm_url = f"https://www.tikwm.com/api/?url={urllib.parse.quote(clean_url, safe='')}"
                t_req = urllib.request.Request(tikwm_url, headers=chrome_headers)
                with urllib.request.urlopen(t_req, context=ctx, timeout=8) as t_resp:
                    tdata = json.loads(t_resp.read().decode("utf-8", errors="ignore"))
                    d_obj = tdata.get("data") or {}
                    if not cover_url:
                        cover_url = d_obj.get("origin_cover") or d_obj.get("cover") or d_obj.get("ai_dynamic_cover") or ""
                    if not meta["title"] and d_obj.get("title"):
                        meta["title"] = str(d_obj.get("title")).strip()
            except Exception as e:
                print(f"tikwm fallback notice: {e}")

        # Fallback 2: TikTok oEmbed API
        if not cover_url or not meta["title"]:
            try:
                api_url = f"https://www.tiktok.com/oembed?url={urllib.parse.quote(clean_url, safe='')}"
                req = urllib.request.Request(api_url, headers=chrome_headers)
                with urllib.request.urlopen(req, context=ctx, timeout=5) as resp:
                    data = json.loads(resp.read().decode())
                    if not cover_url and data.get("thumbnail_url"):
                        cover_url = data["thumbnail_url"]
                    if not meta["title"] and data.get("title"):
                        meta["title"] = data["title"]
            except Exception:
                pass

        # Download & embed cover as persistent Data URI so TikTok's signed CDN link never expires
        if cover_url:
            persisted = _download_thumbnail_as_data_uri(cover_url, referer="https://www.tiktok.com/")
            meta["thumbnail_url"] = persisted or cover_url

    return meta

@app.get("/api/videos/extract-meta")
def extract_video_meta(url: str, current_user: User = Depends(get_current_user)):
    meta = fetch_video_metadata(url)
    embed = convert_to_embed_url(url)
    return {"success": True, "thumbnail_url": meta.get("thumbnail_url", ""), "title": meta.get("title", ""), "embed_url": embed}

@app.get("/api/videos")
def get_videos(category: Optional[str] = None, query: Optional[str] = None, db: Session = Depends(get_db)):
    try:
        q = db.query(VideoCourse)
        if category and category != "ALL" and category != "":
            q = q.filter(VideoCourse.category == category)
        if query:
            search_pattern = f"%{query.strip()}%"
            q = q.filter(
                or_(
                    VideoCourse.title.ilike(search_pattern),
                    VideoCourse.description.ilike(search_pattern),
                    VideoCourse.instructor.ilike(search_pattern)
                )
            )
        videos = q.order_by(VideoCourse.id.desc()).all()
        # Fast sync: only fast string conversions, no blocking HTTP calls
        has_changes = False
        for v in videos:
            try:
                expected_embed = convert_to_embed_url(v.video_url)
                if expected_embed and v.embed_url != expected_embed:
                    v.embed_url = expected_embed
                    has_changes = True
                if not getattr(v, "thumbnail_url", None):
                    yt_match = re.search(r'(?:youtube\.com\/(?:watch\?v=|shorts\/|embed\/)|youtu\.be\/(?:shorts\/)?)([^?&/]+)', v.video_url or "")
                    if yt_match:
                        v.thumbnail_url = f"https://img.youtube.com/vi/{yt_match.group(1)}/hqdefault.jpg"
                        has_changes = True
            except Exception:
                pass
        if has_changes:
            try:
                db.commit()
            except Exception:
                db.rollback()
        return videos
    except Exception as e:
        print("Error in get_videos, attempting migration auto-heal:", e)
        safe_migrate_columns()
        try:
            return db.query(VideoCourse).order_by(VideoCourse.id.desc()).all()
        except Exception as retry_err:
            print("Retry query failed:", retry_err)
            return []

@app.post("/api/videos")
def create_video(payload: VideoCourseSchema, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    embed = convert_to_embed_url(payload.video_url)
    thumb = (payload.thumbnail_url or "").strip()
    if not thumb:
        meta = fetch_video_metadata(payload.video_url)
        thumb = meta.get("thumbnail_url") or ""
        
    v = VideoCourse(
        title=payload.title,
        category=payload.category or "ทั่วไป",
        video_url=payload.video_url,
        embed_url=embed,
        thumbnail_url=thumb,
        description=payload.description,
        instructor=payload.instructor or "กัวซา เฮ้าส์",
        duration=payload.duration,
        created_by_user_id=current_user.id
    )
    db.add(v)
    db.commit()
    db.refresh(v)
    return {"success": True, "message": "เพิ่มคลิปการสอนเรียบร้อยแล้ว", "video": v}

@app.put("/api/videos/{video_id}")
def update_video(video_id: int, payload: VideoCourseSchema, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    v = db.query(VideoCourse).filter(VideoCourse.id == video_id).first()
    if not v:
        raise HTTPException(status_code=404, detail="ไม่พบคลิปการสอนที่ต้องการแก้ไข")
    
    embed = convert_to_embed_url(payload.video_url)
    thumb = (payload.thumbnail_url or "").strip()
    if not thumb:
        meta = fetch_video_metadata(payload.video_url)
        thumb = meta.get("thumbnail_url") or ""

    v.title = payload.title
    v.category = payload.category or "ทั่วไป"
    v.video_url = payload.video_url
    v.embed_url = embed
    v.thumbnail_url = thumb
    v.description = payload.description
    v.instructor = payload.instructor or "กัวซา เฮ้าส์"
    v.duration = payload.duration
    db.commit()
    db.refresh(v)
    return {"success": True, "message": "อัปเดตข้อมูลคลิปการสอนเรียบร้อยแล้ว", "video": v}

@app.delete("/api/videos/{video_id}")
def delete_video(video_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    v = db.query(VideoCourse).filter(VideoCourse.id == video_id).first()
    if not v:
        raise HTTPException(status_code=404, detail="ไม่พบคลิปการสอนที่ต้องการลบ")
    
    db.delete(v)
    db.commit()
    return {"success": True, "message": "ลบคลิปการสอนเรียบร้อยแล้ว"}

# ----------------- SLIDE BANNERS API -----------------
class BannerCreate(BaseModel):
    title: Optional[str] = ""
    subtitle: Optional[str] = ""
    description: Optional[str] = ""
    image_url: str
    link_url: Optional[str] = ""
    order_index: Optional[int] = 0
    is_active: Optional[bool] = True

class BannerUpdate(BaseModel):
    title: Optional[str] = None
    subtitle: Optional[str] = None
    description: Optional[str] = None
    image_url: Optional[str] = None
    link_url: Optional[str] = None
    order_index: Optional[int] = None
    is_active: Optional[bool] = None

@app.get("/api/banners")
def get_public_banners(db: Session = Depends(get_db)):
    """Public endpoint: returns all active banners ordered by order_index and id."""
    banners = db.query(SlideBanner).filter(SlideBanner.is_active == True).order_by(SlideBanner.order_index.asc(), SlideBanner.id.asc()).all()
    result = []
    for b in banners:
        img_url = b.image_url or ""
        if img_url.startswith("data:image/"):
            img_url = f"/api/banners/{b.id}/image"
        result.append({
            "id": b.id,
            "title": b.title,
            "subtitle": b.subtitle,
            "description": b.description,
            "image_url": img_url,
            "link_url": b.link_url,
            "order_index": b.order_index,
            "is_active": b.is_active
        })
    return result

@app.get("/api/banners/{banner_id}/image")
def get_banner_image(banner_id: int, db: Session = Depends(get_db)):
    b = db.query(SlideBanner).filter(SlideBanner.id == banner_id).first()
    if not b or not b.image_url:
        raise HTTPException(status_code=404, detail="Image not found")
    resp = _serve_data_uri_image(b.image_url, max_width=1440)
    if resp is not None:
        return resp
    return RedirectResponse(url=b.image_url)

@app.get("/api/admin/banners")
def get_admin_banners(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Admin endpoint: returns all banners ordered by order_index and id."""
    return db.query(SlideBanner).order_by(SlideBanner.order_index.asc(), SlideBanner.id.asc()).all()

@app.post("/api/admin/banners")
def create_banner(payload: BannerCreate, request: Request, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    banner = SlideBanner(
        title=payload.title or "",
        subtitle=payload.subtitle or "",
        description=payload.description or "",
        image_url=payload.image_url,
        link_url=payload.link_url or "",
        order_index=payload.order_index or 0,
        is_active=True if payload.is_active is None else payload.is_active
    )
    db.add(banner)
    db.commit()
    db.refresh(banner)
    create_audit_log(
        db=db,
        action="CREATE_BANNER",
        target_type="banner",
        target_id=str(banner.id),
        details=f"Created slide banner ID={banner.id} title='{banner.title}'",
        user=current_user,
        request=request
    )
    return {
        "success": True, 
        "message": "เพิ่มภาพแบนเนอร์สำเร็จ", 
        "banner_id": banner.id,
        "banner": {
            "id": banner.id,
            "title": banner.title,
            "subtitle": banner.subtitle,
            "description": banner.description,
            "image_url": banner.image_url,
            "link_url": banner.link_url,
            "order_index": banner.order_index,
            "is_active": banner.is_active
        }
    }

@app.put("/api/admin/banners/{banner_id}")
def update_banner(banner_id: int, payload: BannerUpdate, request: Request, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    banner = db.query(SlideBanner).filter(SlideBanner.id == banner_id).first()
    if not banner:
        raise HTTPException(status_code=404, detail="ไม่พบแบนเนอร์ที่ต้องการแก้ไข")
    
    if payload.title is not None:
        banner.title = payload.title
    if payload.subtitle is not None:
        banner.subtitle = payload.subtitle
    if payload.description is not None:
        banner.description = payload.description
    if payload.image_url is not None:
        banner.image_url = payload.image_url
    if payload.link_url is not None:
        banner.link_url = payload.link_url
    if payload.order_index is not None:
        banner.order_index = payload.order_index
    if payload.is_active is not None:
        banner.is_active = payload.is_active
        
    db.commit()
    db.refresh(banner)
    create_audit_log(
        db=db,
        action="UPDATE_BANNER",
        target_type="banner",
        target_id=str(banner.id),
        details=f"Updated slide banner ID={banner.id}",
        user=current_user,
        request=request
    )
    return {
        "success": True, 
        "message": "อัปเดตแบนเนอร์สำเร็จ",
        "banner": {
            "id": banner.id,
            "title": banner.title,
            "subtitle": banner.subtitle,
            "description": banner.description,
            "image_url": banner.image_url,
            "link_url": banner.link_url,
            "order_index": banner.order_index,
            "is_active": banner.is_active
        }
    }

@app.delete("/api/admin/banners/{banner_id}")
def delete_banner(banner_id: int, request: Request, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    banner = db.query(SlideBanner).filter(SlideBanner.id == banner_id).first()
    if not banner:
        raise HTTPException(status_code=404, detail="ไม่พบแบนเนอร์ที่ต้องการลบ")
    
    db.delete(banner)
    db.commit()
    create_audit_log(
        db=db,
        action="DELETE_BANNER",
        target_type="banner",
        target_id=str(banner_id),
        details=f"Deleted slide banner ID={banner_id}",
        user=current_user,
        request=request
    )
    return {"success": True, "message": "ลบแบนเนอร์เรียบร้อยแล้ว"}

# ----------------- SITE SETTINGS API -----------------
class SiteSettingsUpdate(BaseModel):
    settings: Dict[str, Optional[str]]

PUBLIC_SETTING_KEYS = {
    "contact_phone",
    "contact_address",
    "contact_line_url",
    "contact_line_id",
    "contact_facebook_url",
    "contact_tiktok_url",
    "contact_instagram_url",
    "contact_youtube_url",
    "contact_email",
    "company_name",
    "company_name_en",
    "hero_title",
    "hero_subtitle",
    "footer_text"
}

@app.get("/api/settings")
def get_public_settings(db: Session = Depends(get_db)):
    """Public endpoint: returns only public contact and branding settings."""
    rows = db.query(SiteSetting).filter(SiteSetting.key.in_(PUBLIC_SETTING_KEYS)).all()
    return {row.key: row.value for row in rows}

@app.post("/api/admin/settings")
def update_admin_settings(payload: SiteSettingsUpdate, request: Request, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Admin endpoint: updates or creates site settings."""
    for key, value in payload.settings.items():
        if key:
            setting = db.query(SiteSetting).filter(SiteSetting.key == key).first()
            if setting:
                setting.value = value or ""
            else:
                db.add(SiteSetting(key=key, value=value or ""))
    db.commit()
    create_audit_log(
        db=db,
        action="UPDATE_SITE_SETTINGS",
        target_type="settings",
        target_id="general",
        details=f"Updated site settings: {list(payload.settings.keys())}",
        user=current_user,
        request=request
    )
    rows = db.query(SiteSetting).all()
    return {"success": True, "message": "บันทึกการตั้งค่าเว็บไซต์สำเร็จ", "settings": {row.key: row.value for row in rows}}

def _backfill_missing_tiktok_thumbnails():
    try:
        import time, fcntl
        lock_file = open("/tmp/guasha_tiktok_backfill.lock", "w")
        try:
            fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            lock_file.close()
            return
        from database import SessionLocal
        db = SessionLocal()
        try:
            videos = db.query(VideoCourse).all()
            updated = 0
            for v in videos:
                if v.video_url and "tiktok.com" in v.video_url:
                    cur_thumb = (v.thumbnail_url or "").strip()
                    if not cur_thumb or "tiktokcdn" in cur_thumb:
                        meta = fetch_video_metadata(v.video_url)
                        if meta.get("thumbnail_url"):
                            v.thumbnail_url = meta["thumbnail_url"]
                            db.commit()
                            updated += 1
                        time.sleep(1.5)
            if updated:
                print(f"✅ Backfilled {updated} TikTok video thumbnail(s) permanently.")
        finally:
            db.close()
            lock_file.close()
    except Exception as e:
        print("TikTok thumbnail backfill notice:", e)

@app.on_event("startup")
def startup_resequence_all():
    try:
        from database import SessionLocal
        db = SessionLocal()
        resequence_documents(db)
        resequence_expenses(db)
        db.commit()
        db.close()
        print("✅ Automatically resequenced all documents and expenses by date on startup.")
    except Exception as e:
        print("Startup resequence notice:", e)
    try:
        import threading
        threading.Thread(target=_backfill_missing_tiktok_thumbnails, daemon=True).start()
    except Exception:
        pass

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="127.0.0.1", port=8000, reload=True)

