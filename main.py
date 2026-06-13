"""Image processing API - self-hosted service with usage-based billing."""

import io
import json
import os
import time
import secrets
import tempfile
from pathlib import Path
from urllib.parse import urlparse

import stripe
from fastapi import FastAPI, HTTPException, Header, UploadFile, File, Form, Request
from fastapi.responses import HTMLResponse, Response, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware
from PIL import Image
from typing import Optional
from pydantic import BaseModel

import db
from dotenv import load_dotenv
load_dotenv()

# ── Config ──────────────────────────────────────────────────────────────

STRIPE_SECRET_KEY = os.environ.get("STRIPE_SECRET_KEY", "")
STRIPE_WEBHOOK_SECRET = os.environ.get("STRIPE_WEBHOOK_SECRET", "")
DOMAIN = os.environ.get("DOMAIN", "https://imgpro.xyz")

if STRIPE_SECRET_KEY:
    stripe.api_key = STRIPE_SECRET_KEY

RAPIDAPI_PROXY_SECRET = os.environ.get("RAPIDAPI_PROXY_SECRET", "")

ALLOWED_FORMATS = {"jpeg", "jpg", "png", "webp", "gif", "bmp", "tiff", "ico"}
ALLOWED_FORMATS.add("avif")
MAX_FILE_SIZE = 50 * 1024 * 1024  # 50 MB
TEMP_DIR = Path(tempfile.gettempdir()) / "imgapi"
TEMP_DIR.mkdir(parents=True, exist_ok=True)

# ── App Setup ───────────────────────────────────────────────────────────

class APIError(Exception):
    def __init__(self, status_code: int, detail: str, code: str = "error"):
        self.status_code = status_code
        self.detail = detail
        self.code = code


app = FastAPI(
    title="ImageOptim API",
    description="Simple, affordable image processing. Compress, resize, and convert images with a single API call.",
    version="1.0.0",
    docs_url="/docs",
    redoc_url=None,
)

@app.exception_handler(HTTPException)
async def http_exception_handler(request: Request, exc: HTTPException):
    return Response(
        content=json.dumps({"error": exc.detail, "code": "http_error"}),
        status_code=exc.status_code,
        media_type="application/json",
    )


@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    import traceback
    if isinstance(exc, HTTPException):
        return Response(
            content=json.dumps({"error": exc.detail, "code": "http_error"}),
            status_code=exc.status_code,
            media_type="application/json",
        )
    if isinstance(exc, APIError):
        return Response(
            content=json.dumps({"error": exc.detail, "code": exc.code}),
            status_code=exc.status_code,
            media_type="application/json",
        )
    # Log unexpected errors
    print(f"Unhandled error: {exc}\n{traceback.format_exc()}")
    return Response(
        content=json.dumps({"error": "Internal server error", "code": "internal_error"}),
        status_code=500,
        media_type="application/json",
    )

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

db.init_db()

# ── Helpers ─────────────────────────────────────────────────────────────

SUPPORTED_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".tiff", ".ico"}
SUPPORTED_EXTENSIONS.add(".avif")


def get_api_key_id(x_api_key: str = Header(...)):
    key = db.lookup_key(x_api_key)
    if not key:
        raise HTTPException(401, "Invalid or inactive API key")
    return key["id"]
def resolve_api_key(request: Request, x_api_key: str = None) -> int:
    """Resolve api_key_id from x-api-key header OR RapidAPI proxy headers.
    
    When RapidAPI proxy forwards a request, it includes X-RapidAPI-Proxy-Secret
    to verify authenticity. If that matches our secret, we skip our own auth
    and use a shared internal key for usage tracking.
    """
    # 1. Check for RapidAPI proxy
    if RAPIDAPI_PROXY_SECRET:
        proxy_secret = request.headers.get("x-rapidapi-proxy-secret", "")
        if proxy_secret and proxy_secret == RAPIDAPI_PROXY_SECRET:
            return db.get_or_create_rapidapi_key()
    
    # 2. Fall back to our own auth
    if not x_api_key:
        raise HTTPException(401, "Missing API key. Provide x-api-key header.")
    key = db.lookup_key(x_api_key)
    if not key:
        raise HTTPException(401, "Invalid or inactive API key")
    return key["id"]


def check_quota(api_key_id: int) -> tuple:
    """Returns (quota_used, quota_limit, is_free_tier) or raises 429."""
    # RapidAPI handles its own auth/billing; skip our quota check
    rapidapi_key_id = db.get_or_create_rapidapi_key()
    if api_key_id == rapidapi_key_id:
        return (0, 999_999_999)
    
    now = int(time.time())
    plan = db.get_current_plan(api_key_id)

    if plan and plan["current_period_end"] and plan["current_period_end"] > now:
        limit = plan["monthly_limit"]
        period_start = plan["current_period_start"]
        period_end = plan["current_period_end"]
    else:
        # Default to free plan
        free_plan = db.get_plan_by_name("Free")
        limit = free_plan["monthly_limit"] if free_plan else 50
        # Track current calendar month
        now_t = time.gmtime(now)
        period_start = int(time.mktime((now_t.tm_year, now_t.tm_mon, 1, 0, 0, 0, 0, 0, 0)))
        if now_t.tm_mon == 12:
            period_end = int(time.mktime((now_t.tm_year + 1, 1, 1, 0, 0, 0, 0, 0, 0)))
        else:
            period_end = int(time.mktime((now_t.tm_year, now_t.tm_mon + 1, 1, 0, 0, 0, 0, 0, 0)))

    usage = db.get_usage_in_period(api_key_id, period_start, period_end)
    used = usage["count"]

    if used >= limit:
        raise HTTPException(
            429,
            f"Monthly quota exceeded ({used}/{limit}). "
            f"Upgrade at {DOMAIN}/#pricing",
        )
    return used, limit


def process_image(
    image_data: bytes,
    *,
    quality: Optional[int] = None,
    width: Optional[int] = None,
    height: Optional[int] = None,
    output_format: Optional[str] = None,
    maintain_aspect: bool = True,
) -> tuple[bytes, str, tuple[int, int]]:
    """Process image and return (processed_bytes, mime_type, dimensions)."""
    img = Image.open(io.BytesIO(image_data))
    img.load()

    original_mode = img.mode

    # Resize
    if width or height:
        if maintain_aspect:
            img.thumbnail((width or img.width, height or img.height), Image.LANCZOS)
        else:
            img = img.resize(
                (width or img.width, height or img.height),
                Image.LANCZOS,
            )

    # Determine output format
    fmt = (output_format or img.format or "JPEG").upper()
    if fmt == "JPG":
        fmt = "JPEG"

    if fmt not in {"JPEG", "PNG", "WEBP", "GIF", "BMP", "TIFF", "ICO", "AVIF"}:
        raise HTTPException(400, f"Unsupported output format: {output_format}")

    # Convert RGBA to RGB for JPEG
    if fmt == "JPEG" and img.mode == "RGBA":
        bg = Image.new("RGB", img.size, (255, 255, 255))
        bg.paste(img, mask=img.split()[3])
        img = bg
    elif fmt == "JPEG" and img.mode == "P":
        img = img.convert("RGB")
    elif fmt == "AVIF" and img.mode == "P":
        img = img.convert("RGBA")
    elif fmt == "AVIF" and img.mode not in ("RGBA", "RGB", "P"):
        img = img.convert("RGB")

    # Save
    buf = io.BytesIO()
    save_kwargs = {}
    if fmt in ("JPEG", "WEBP", "AVIF") and quality is not None:
        save_kwargs["quality"] = max(1, min(100, quality))
    if fmt == "PNG" and quality is not None:
        # PNG uses compress_level 0-9; map quality 1-100 to 9-0
        save_kwargs["compress_level"] = max(0, min(9, int((100 - quality) / 11)))

    img.save(buf, format=fmt, **save_kwargs)
    buf.seek(0)

    mime_map = {
        "JPEG": "image/jpeg",
        "PNG": "image/png",
        "WEBP": "image/webp",
        "GIF": "image/gif",
        "BMP": "image/bmp",
        "TIFF": "image/tiff",
        "AVIF": "image/avif",
        "ICO": "image/x-icon",
    }

    return buf.getvalue(), mime_map.get(fmt, "application/octet-stream"), img.size


# ── API Endpoints ───────────────────────────────────────────────────────

@app.get("/", response_class=HTMLResponse)
def landing_page():
    return HTMLResponse(LANDING_HTML)


@app.post("/v1/compress")
def compress(
    request: Request,
    file: UploadFile = File(...),
    quality: int = Form(80),
    x_api_key: str = Header(None),
):
    api_key_id = resolve_api_key(request, x_api_key)
    check_quota(api_key_id)

    data = file.file.read()
    if len(data) > MAX_FILE_SIZE:
        raise HTTPException(413, "File too large (max 50 MB)")

    result, mime, dims = process_image(data, quality=quality)
    db.log_usage(api_key_id, "/v1/compress", len(data), len(result))

    return Response(
        content=result,
        media_type=mime,
        headers={
            "X-Original-Size": str(len(data)),
            "X-Compressed-Size": str(len(result)),
            "X-Savings-Pct": f"{(1 - len(result)/len(data)) * 100:.1f}",
        },
    )


@app.post("/v1/resize")
def resize(
    request: Request,
    file: UploadFile = File(...),
    width: int = Form(0),
    height: int = Form(0),
    quality: int = Form(85),
    x_api_key: str = Header(None),
):
    api_key_id = resolve_api_key(request, x_api_key)
    check_quota(api_key_id)

    if width <= 0 and height <= 0:
        raise HTTPException(400, "Provide at least one of width or height")

    data = file.file.read()
    if len(data) > MAX_FILE_SIZE:
        raise HTTPException(413, "File too large (max 50 MB)")

    result, mime, dims = process_image(
        data,
        width=width if width > 0 else None,
        height=height if height > 0 else None,
        quality=quality,
    )
    db.log_usage(api_key_id, "/v1/resize", len(data), len(result))

    return Response(
        content=result,
        media_type=mime,
        headers={
            "X-Original-Size": str(len(data)),
            "X-Output-Size": str(len(result)),
            "X-Output-Width": str(dims[0]),
            "X-Output-Height": str(dims[1]),
        },
    )


@app.post("/v1/convert")
def convert(
    request: Request,
    file: UploadFile = File(...),
    format: str = Form("webp"),
    quality: int = Form(85),
    x_api_key: str = Header(None),
):
    api_key_id = resolve_api_key(request, x_api_key)
    check_quota(api_key_id)

    data = file.file.read()
    if len(data) > MAX_FILE_SIZE:
        raise HTTPException(413, "File too large (max 50 MB)")

    result, mime, dims = process_image(data, output_format=format, quality=quality)
    db.log_usage(api_key_id, "/v1/convert", len(data), len(result))

    return Response(
        content=result,
        media_type=mime,
        headers={
            "X-Original-Size": str(len(data)),
            "X-Output-Size": str(len(result)),
        },
    )


@app.post("/v1/optimize")
def optimize(
    request: Request,
    file: UploadFile = File(...),
    quality: int = Form(80),
    x_api_key: str = Header(None),
):
    """Auto-optimize: compress and convert to the most efficient format."""
    api_key_id = resolve_api_key(request, x_api_key)
    check_quota(api_key_id)

    data = file.file.read()
    if len(data) > MAX_FILE_SIZE:
        raise HTTPException(413, "File too large (max 50 MB)")

    # Try webp first, then jpeg, compare sizes
    webp_result, webp_mime, _ = process_image(data, output_format="webp", quality=quality)
    jpeg_result, jpeg_mime, _ = process_image(data, output_format="jpeg", quality=quality)

    # Pick smallest
    if len(webp_result) <= len(jpeg_result):
        result, mime = webp_result, webp_mime
    else:
        result, mime = jpeg_result, jpeg_mime

    db.log_usage(api_key_id, "/v1/optimize", len(data), len(result))

    return Response(
        content=result,
        media_type=mime,
        headers={
            "X-Original-Size": str(len(data)),
            "X-Output-Size": str(len(result)),
            "X-Savings-Pct": f"{(1 - len(result)/len(data)) * 100:.1f}",
            "X-Output-Format": "webp" if len(webp_result) <= len(jpeg_result) else "jpeg",
        },
    )


@app.get("/v1/usage")
def get_usage(
    request: Request,
    x_api_key: str = Header(None),
):
    api_key_id = resolve_api_key(request, x_api_key)
    now = int(time.time())

    plan = db.get_current_plan(api_key_id)
    if plan and plan["current_period_end"] and plan["current_period_end"] > now:
        limit = plan["monthly_limit"]
        period_start = plan["current_period_start"]
        period_end = plan["current_period_end"]
        plan_name = plan["name"]
    else:
        plan = db.get_plan_by_name("Free")
        limit = plan["monthly_limit"] if plan else 50
        plan_name = "Free"
        now_t = time.gmtime(now)
        period_start = int(time.mktime((now_t.tm_year, now_t.tm_mon, 1, 0, 0, 0, 0, 0, 0)))
        if now_t.tm_mon == 12:
            period_end = int(time.mktime((now_t.tm_year + 1, 1, 1, 0, 0, 0, 0, 0, 0)))
        else:
            period_end = int(time.mktime((now_t.tm_year, now_t.tm_mon + 1, 1, 0, 0, 0, 0, 0, 0)))

    usage = db.get_usage_in_period(api_key_id, period_start, period_end)

    return {
        "plan": plan_name,
        "limit": limit,
        "used": usage["count"],
        "remaining": max(0, limit - usage["count"]),
        "total_input_bytes": usage["total_in"],
        "period_start": period_start,
        "period_end": period_end,
    }


@app.post("/auth/signup")
def signup(email: str = Form(""), label: str = Form("")):
    raw_key, key_id = db.create_api_key(label=label, email=email)
    return {
        "api_key": raw_key,
        "message": "Free tier: 50 images/month. Upgrade for more.",
    }


@app.get("/v1/plans")
def list_plans():
    plans = db.get_all_plans()
    return [
        {
            "name": p["name"],
            "monthly_limit": p["monthly_limit"],
            "price_cents": p["price_cents"],
            "price_dollars": f"${p['price_cents']/100:.2f}",
        }
        for p in plans
    ]


# ── Stripe Checkout ────────────────────────────────────────────────────

class CheckoutRequest(BaseModel):
    plan: str
    api_key: str
    success_url: str = ""


@app.post("/billing/create-checkout")
def create_checkout(req: CheckoutRequest):
    if not STRIPE_SECRET_KEY:
        raise HTTPException(503, "Stripe not configured. Set STRIPE_SECRET_KEY.")

    key = db.lookup_key(req.api_key)
    if not key:
        raise HTTPException(401, "Invalid API key")

    plan = db.get_plan_by_name(req.plan)
    if not plan:
        raise HTTPException(404, f"Unknown plan: {req.plan}")

    if plan["price_cents"] == 0:
        raise HTTPException(400, "Free plan cannot be purchased")

    # If no Stripe price ID, create one
    price_id = plan.get("stripe_price_id", "")
    if not price_id:
        product = stripe.Product.create(name=f"ImageOptim {plan['name']}")
        price = stripe.Price.create(
            product=product.id,
            unit_amount=plan["price_cents"],
            currency="usd",
            recurring={"interval": "month"},
        )
        price_id = price.id
        db.set_stripe_price_id(plan["name"], price_id)

    session = stripe.checkout.Session.create(
        line_items=[{"price": price_id, "quantity": 1}],
        mode="subscription",
        success_url=req.success_url or f"{DOMAIN}/billing/success?session_id={{CHECKOUT_SESSION_ID}}",
        cancel_url=f"{DOMAIN}/",
        metadata={"api_key_id": str(key["id"]), "plan": plan["name"]},
    )

    return {"checkout_url": session.url, "session_id": session.id}


@app.post("/stripe/webhook")
async def stripe_webhook(request: Request):
    if not STRIPE_WEBHOOK_SECRET:
        raise HTTPException(503, "Webhook secret not configured")

    payload = await request.body()
    sig_header = request.headers.get("stripe-signature", "")

    try:
        event = stripe.Webhook.construct_event(payload, sig_header, STRIPE_WEBHOOK_SECRET)
    except ValueError:
        raise HTTPException(400, "Invalid payload")
    except stripe.error.SignatureVerificationError:
        raise HTTPException(400, "Invalid signature")

    if event["type"] == "checkout.session.completed":
        session = event["data"]["object"]
        api_key_id = int(session["metadata"]["api_key_id"])
        plan_name = session["metadata"]["plan"]
        sub_id = session.get("subscription", "")
        period_start = session.get("created", int(time.time()))
        period_end = period_start + 30 * 86400
        db.activate_subscription(
            api_key_id, plan_name, sub_id, period_start, period_end
        )

    elif event["type"] == "invoice.paid":
        invoice = event["data"]["object"]
        sub_id = invoice.get("subscription", "")
        if sub_id:
            # Extend the subscription period
            try:
                sub = stripe.Subscription.retrieve(sub_id)
                conn = db.get_db()
                conn.execute(
                    "UPDATE subscriptions SET current_period_start=?, current_period_end=? "
                    "WHERE stripe_subscription_id=? AND is_active=1",
                    (sub.current_period_start, sub.current_period_end, sub_id),
                )
                conn.commit()
                conn.close()
            except Exception:
                pass

    return {"ok": True}


# ── Landing Page HTML ──────────────────────────────────────────────────

LANDING_HTML = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>ImageOptim API — Image Compression, Resize &amp; Conversion API</title>
<meta name="description" content="Free image processing API. Compress JPEG/PNG/WebP, resize images, and convert formats with a single HTTP request. 50 free images/month.">
<meta name="keywords" content="image compression API, image resize API, image convert API, free image API, WebP conversion, AVIF, image optimizer">
<meta property="og:title" content="ImageOptim API">
<meta property="og:description" content="Compress, resize, and convert images with a simple REST API.">
<meta property="og:type" content="website">
<meta property="og:url" content="https://imgpro.xyz">
<style>
  :root {
    --bg: #0f1117;
    --surface: #1a1d27;
    --border: #2a2d3a;
    --text: #e4e6f0;
    --text-muted: #8b8fa3;
    --accent: #6c5ce7;
    --accent-hover: #7d6ff0;
    --green: #00ce7c;
    --radius: 8px;
  }
  * { box-sizing: border-box; margin: 0; padding: 0; }
  body {
    font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
    background: var(--bg);
    color: var(--text);
    line-height: 1.6;
  }
  .container { max-width: 960px; margin: 0 auto; padding: 0 20px; }

  /* Hero */
  .hero {
    padding: 80px 0 60px;
    text-align: center;
  }
  .hero h1 {
    font-size: 3rem;
    font-weight: 800;
    background: linear-gradient(135deg, var(--accent), var(--green));
    -webkit-background-clip: text;
    -webkit-text-fill-color: transparent;
    background-clip: text;
    letter-spacing: -1px;
  }
  .hero p {
    font-size: 1.2rem;
    color: var(--text-muted);
    max-width: 600px;
    margin: 16px auto 32px;
  }
  .hero .cta {
    display: inline-block;
    background: var(--accent);
    color: #fff;
    padding: 14px 32px;
    border-radius: var(--radius);
    text-decoration: none;
    font-weight: 600;
    transition: background .2s;
  }
  .hero .cta:hover { background: var(--accent-hover); }
  .demo-key {
    margin-top: 20px;
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: var(--radius);
    padding: 12px 16px;
    font-family: 'SF Mono', 'Cascadia Code', monospace;
    font-size: .85rem;
    color: var(--text-muted);
    display: inline-block;
  }

  /* Endpoints */
  .endpoints { padding: 40px 0; }
  .endpoints h2 { font-size: 1.5rem; margin-bottom: 24px; }
  .endpoint {
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: var(--radius);
    padding: 20px 24px;
    margin-bottom: 12px;
  }
  .endpoint .method {
    display: inline-block;
    font-weight: 700;
    font-size: .8rem;
    padding: 3px 8px;
    border-radius: 4px;
    background: var(--accent);
    color: #fff;
    margin-right: 8px;
    text-transform: uppercase;
  }
  .endpoint .path {
    font-family: 'SF Mono', monospace;
    font-weight: 600;
  }
  .endpoint .desc {
    color: var(--text-muted);
    margin-top: 6px;
    font-size: .95rem;
  }
  .endpoint code {
    display: block;
    background: #0a0c12;
    border: 1px solid var(--border);
    border-radius: 4px;
    padding: 12px 16px;
    margin-top: 10px;
    font-size: .82rem;
    white-space: pre-wrap;
    color: var(--green);
  }

  /* Pricing */
  .pricing { padding: 40px 0 80px; }
  .pricing h2 { font-size: 1.5rem; margin-bottom: 24px; }
  .plans {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
    gap: 16px;
  }
  .plan {
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: var(--radius);
    padding: 24px;
    text-align: center;
  }
  .plan .name { font-weight: 700; font-size: 1.1rem; }
  .plan .price {
    font-size: 2rem;
    font-weight: 800;
    margin: 12px 0;
  }
  .plan .price span { font-size: 1rem; color: var(--text-muted); }
  .plan .limit { color: var(--text-muted); font-size: .9rem; margin-bottom: 16px; }
  .plan .btn {
    display: inline-block;
    padding: 10px 24px;
    border-radius: var(--radius);
    text-decoration: none;
    font-weight: 600;
    transition: background .2s;
  }
  .plan-free .btn {
    background: transparent;
    border: 1px solid var(--border);
    color: var(--text);
  }
  .plan-free .btn:hover { background: var(--border); }
  .plan-paid .btn {
    background: var(--accent);
    color: #fff;
  }
  .plan-paid .btn:hover { background: var(--accent-hover); }
  .plan.featured {
    border-color: var(--accent);
    transform: scale(1.03);
  }
  @media (max-width: 600px) {
    .hero h1 { font-size: 2rem; }
    .plans { grid-template-columns: 1fr; }
    .plan.featured { transform: none; }
  }
</style>
</head>
<body>

<div class="hero">
  <div class="container">
    <h1>ImageOptim API</h1>
    <p>Compress, resize, and convert images with a single HTTP request. No queues, no SDKs — just curl.</p>
    <a href="#pricing" class="cta">Get API Key →</a>
    <div id="key-display" style="margin-top:20px;background:var(--surface);border:1px solid var(--border);border-radius:var(--radius);padding:16px 20px;display:none">
      <div style="font-family:monospace;font-size:.85rem;color:var(--green);word-break:break-all" id="api-key-text"></div>
      <button onclick="copyKey()" style="margin-top:8px;background:transparent;border:1px solid var(--border);color:var(--text);padding:6px 16px;border-radius:4px;cursor:pointer;font-size:.8rem">📋 Copy Key</button>
      <div style="margin-top:8px;font-size:.8rem;color:var(--text-muted)">Free: 50 images/month · No credit card needed</div>
    </div>
  </div>
</div>

<div class="endpoints">
  <div class="container">
    <h2>API Endpoints</h2>

    <div class="endpoint">
      <span class="method">POST</span><span class="path">/v1/compress</span>
      <div class="desc">Compress an image. Reduces file size while maintaining quality.</div>
      <code>curl -X POST $DOMAIN/v1/compress \<br>
        -H "x-api-key: YOUR_KEY" \<br>
        -F "file=@image.jpg" -F "quality=80"</code>
    </div>

    <div class="endpoint">
      <span class="method">POST</span><span class="path">/v1/resize</span>
      <div class="desc">Resize an image to exact or maximum dimensions (maintains aspect ratio).</div>
      <code>curl -X POST $DOMAIN/v1/resize \<br>
        -H "x-api-key: YOUR_KEY" \<br>
        -F "file=@image.jpg" -F "width=800"</code>
    </div>

    <div class="endpoint">
      <span class="method">POST</span><span class="path">/v1/convert</span>
      <div class="desc">Convert between formats: JPEG, PNG, WebP, AVIF, GIF, BMP, TIFF, ICO.</div>
      <code>curl -X POST $DOMAIN/v1/convert \<br>
        -H "x-api-key: YOUR_KEY" \<br>
        -F "file=@image.png" -F "format=webp"</code>
    </div>

    <div class="endpoint">
      <span class="method">POST</span><span class="path">/v1/optimize</span>
      <div class="desc">Auto-optimize — picks the best format (WebP or JPEG) for smallest file size.</div>
      <code>curl -X POST $DOMAIN/v1/optimize \<br>
        -H "x-api-key: YOUR_KEY" \<br>
        -F "file=@image.jpg" -F "quality=80"</code>
    </div>

    <div class="endpoint">
      <span class="method">GET</span><span class="path">/v1/usage</span>
      <div class="desc">Check your current plan, usage count, and remaining quota.</div>
      <code>curl $DOMAIN/v1/usage -H "x-api-key: YOUR_KEY"</code>
    </div>

    <div class="endpoint">
      <span class="method">POST</span><span class="path">/auth/signup</span>
      <div class="desc">Get a free API key (50 images/month).</div>
      <code>curl -X POST $DOMAIN/auth/signup -F "email=you@example.com"</code>
    </div>
    <div class="endpoint">
      <span class="method">GET</span><span class="path">/v1/stats</span>
      <div class="desc">Detailed usage analytics — breakdown by endpoint and daily activity.</div>
      <code>curl $DOMAIN/v1/stats -H "x-api-key: YOUR_KEY"</code>
    </div>  </div>
</div>

<div class="pricing" id="pricing">
  <div class="container">
    <h2>Pricing</h2>
    <div class="plans" id="plans">
      <div class="plan plan-free">
        <div class="name">Free</div>
        <div class="price">$0<span>/mo</span></div>
        <div class="limit">50 images / month</div>
        <button class="cta" onclick="getFreeKey(this)" style="background:var(--accent);color:#fff;padding:14px 32px;border-radius:var(--radius);border:none;font-weight:600;cursor:pointer;font-size:1rem">Get Free API Key →</button>
      </div>
      <div class="plan plan-paid">
        <div class="name">Starter</div>
        <div class="price">$5<span>/mo</span></div>
        <div class="limit">500 images / month</div>
        <a class="btn" href="#">Subscribe</a>
      </div>
      <div class="plan plan-paid featured">
        <div class="name">Pro</div>
        <div class="price">$10<span>/mo</span></div>
        <div class="limit">2,000 images / month</div>
        <a class="btn" href="#">Subscribe</a>
      </div>
      <div class="plan plan-paid">
        <div class="name">Unlimited</div>
        <div class="price">$30<span>/mo</span></div>
        <div class="limit">100,000 images / month</div>
        <a class="btn" href="#">Subscribe</a>
      </div>
    </div>
  </div>
</div>

<footer style="text-align:center;padding:40px 0;color:var(--text-muted);font-size:.85rem;">
  <div class="container">
    <a href="/docs" style="color:var(--accent);">API Docs</a>
    &nbsp;·&nbsp;
    <a href="https://github.com/dycygds/imgpro" style="color:var(--accent);" target="_blank">GitHub</a>
    &nbsp;·&nbsp;
    <a href="https://imgpro.xyz" style="color:var(--accent);">imgpro.xyz</a>
  </div>
  <div class="container" style="margin-top:8px;">Made with ❤️ &mdash; ImageOptim API</div>
</footer>

<script>
function subscribe(plan) {
  const apiKey = prompt('Enter your API key:');
  if (!apiKey) return;
  fetch('/billing/create-checkout', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ plan: plan, api_key: apiKey, success_url: window.location.href })
  })
  .then(r => r.json())
  .then(d => { if (d.checkout_url) window.location.href = d.checkout_url; else alert('Error: ' + JSON.stringify(d)); })
  .catch(e => alert('Error: ' + e));
}
function getFreeKey(btn) {
  btn.textContent = 'Generating...';
  btn.disabled = true;
  fetch('/auth/signup', { method: 'POST' })
  .then(r => r.json())
  .then(d => {
    document.getElementById('key-display').style.display = 'block';
    document.getElementById('api-key-text').textContent = '🔑 Your API Key: ' + d.api_key;
    btn.textContent = '✓ Key Generated!';
    btn.style.background = 'var(--green)';
  })
  .catch(e => {
    btn.textContent = 'Error - Try Again';
    btn.disabled = false;
  });
}
function copyKey() {
  const el = document.getElementById('api-key-text');
  const text = el.textContent.replace('🔑 Your API Key: ','');
  navigator.clipboard.writeText(text).then(() => {
    const btn = document.querySelector('#key-display button');
    btn.textContent = '✓ Copied!';
    setTimeout(() => { btn.textContent = '📋 Copy Key'; }, 2000);
  });
}</script>
</body>
</html>"""


# ── Main ────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    import uvicorn
    port = int(os.environ.get("PORT", 8000))
    host = os.environ.get("HOST", "0.0.0.0")
    uvicorn.run(app, host=host, port=port, log_level="info")
@app.get("/v1/stats")
def get_stats(
    request: Request,
    x_api_key: str = Header(None),
):
    """Get detailed usage statistics for the current period."""
    api_key_id = resolve_api_key(request, x_api_key)
    now = int(time.time())

    plan = db.get_current_plan(api_key_id)
    if plan and plan["current_period_end"] and plan["current_period_end"] > now:
        period_start = plan["current_period_start"]
        period_end = plan["current_period_end"]
        plan_name = plan["name"]
    else:
        free_plan = db.get_plan_by_name("Free")
        plan_name = "Free"
        now_t = time.gmtime(now)
        period_start = int(time.mktime((now_t.tm_year, now_t.tm_mon, 1, 0, 0, 0, 0, 0, 0)))
        if now_t.tm_mon == 12:
            period_end = int(time.mktime((now_t.tm_year + 1, 1, 1, 0, 0, 0, 0, 0, 0)))
        else:
            period_end = int(time.mktime((now_t.tm_year, now_t.tm_mon + 1, 1, 0, 0, 0, 0, 0, 0)))

    stats = db.get_usage_stats(api_key_id, period_start, period_end)
    return stats
