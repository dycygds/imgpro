# ImageOptim API 🖼️

**Compress, resize, and convert images with a single HTTP request.**
No queues, no SDKs — just `curl`.

→ **[https://imgpro.xyz](https://imgpro.xyz)**
→ **[API Docs (Swagger)](https://imgpro.xyz/docs)**
→ **[RapidAPI Marketplace](https://rapidapi.com/dycygds2011@gmail.com/api/imageoptim-api)**

---

## ✨ Features

| Endpoint | Method | Description |
|----------|--------|-------------|
| `/v1/compress` | POST | Compress JPEG/PNG/WebP/AVIF images |
| `/v1/resize` | POST | Resize to exact or max dimensions |
| `/v1/convert` | POST | Convert between JPEG, PNG, WebP, **AVIF**, GIF, BMP, TIFF, ICO |
| `/v1/optimize` | POST | Auto-pick best format (WebP/JPEG) for smallest size |
| `/v1/usage` | GET | Check plan + remaining quota |
| `/v1/stats` | GET | Detailed usage analytics by endpoint and day |
| `/auth/signup` | POST | Get a free API key (50 images/month) |

**Supported formats:** JPEG, PNG, WebP, **AVIF**, GIF, BMP, TIFF, ICO

---

## 🚀 Quick Start

```bash
# 1. Get your free API key
curl -X POST https://imgpro.xyz/auth/signup

# 2. Compress an image
curl -X POST https://imgpro.xyz/v1/compress \
  -H "x-api-key: YOUR_KEY" \
  -F "file=@photo.jpg" -F "quality=80" -o compressed.jpg

# 3. Convert to AVIF (best compression)
curl -X POST https://imgpro.xyz/v1/convert \
  -H "x-api-key: YOUR_KEY" \
  -F "file=@photo.png" -F "format=avif" -o photo.avif

# 4. Resize to 800px width
curl -X POST https://imgpro.xyz/v1/resize \
  -H "x-api-key: YOUR_KEY" \
  -F "file=@photo.jpg" -F "width=800" -o resized.jpg

# 5. Auto-optimize
curl -X POST https://imgpro.xyz/v1/optimize \
  -H "x-api-key: YOUR_KEY" \
  -F "file=@photo.jpg" -F "quality=80" -o optimized.jpg

# 6. Check usage
curl https://imgpro.xyz/v1/usage -H "x-api-key: YOUR_KEY"
```

---

## 💰 Pricing

| Plan | Monthly Limit | Price |
|------|-------------|-------|
| Free | 50 images | $0 |
| Starter | 500 images | $5/mo |
| Pro | 2,000 images | $10/mo |
| Unlimited | 100,000 images | $30/mo |

All plans include all endpoints. No hidden fees.

---

## 📊 Usage Analytics

Get detailed usage breakdown by endpoint and daily activity:

```bash
curl https://imgpro.xyz/v1/stats -H "x-api-key: YOUR_KEY"
```

Response example:
```json
{
  "total_requests": 142,
  "total_input_bytes": 52428800,
  "total_output_bytes": 10485760,
  "by_endpoint": [
    {"endpoint": "/v1/compress", "count": 80, "total_in_bytes": 30000000, "total_out_bytes": 6000000},
    {"endpoint": "/v1/convert", "count": 42, "total_in_bytes": 15000000, "total_out_bytes": 3000000}
  ],
  "daily": [
    {"day": "2026-06-13", "count": 30, "bytes": 10000000}
  ]
}
```

---

## ❌ Error Handling

All errors return structured JSON:

```json
{"error": "Missing API key. Provide x-api-key header.", "code": "http_error"}
```

**Common error codes:**

| HTTP Status | Code | Meaning |
|-------------|------|---------|
| 400 | `http_error` | Bad request (invalid parameters) |
| 401 | `http_error` | Missing or invalid API key |
| 413 | `http_error` | File too large (max 50 MB) |
| 429 | `http_error` | Monthly quota exceeded |
| 500 | `internal_error` | Server error (retry recommended) |

**Retry strategy:** For 5xx errors, wait 1 second and retry up to 3 times with exponential backoff.

---

## 🐍 Python SDK

```python
import requests

API_KEY = "your_key_here"
API_URL = "https://imgpro.xyz"

# Compress
resp = requests.post(
    f"{API_URL}/v1/compress",
    headers={"x-api-key": API_KEY},
    files={"file": open("photo.jpg", "rb")},
    data={"quality": 80}
)
if resp.status_code == 200:
    with open("compressed.jpg", "wb") as f:
        f.write(resp.content)
    print(f"Saved! {resp.headers['x-original-size']} → {resp.headers['x-compressed-size']} bytes")
else:
    print(f"Error: {resp.json()['error']}")
```

---

## 📘 Node.js SDK

```javascript
const fs = require('fs');
const FormData = require('form-data');
const axios = require('axios');

const API_KEY = 'your_key_here';
const form = new FormData();
form.append('file', fs.createReadStream('photo.jpg'));
form.append('quality', '80');

axios.post('https://imgpro.xyz/v1/compress', form, {
  headers: { 'x-api-key': API_KEY, ...form.getHeaders() },
  responseType: 'stream'
}).then(res => res.data.pipe(fs.createWriteStream('compressed.jpg')));
```

---

## 🌐 RapidAPI

Available on the [RapidAPI Marketplace](https://rapidapi.com/dycygds2011@gmail.com/api/imageoptim-api):

- RapidAPI handles authentication and billing
- No API key needed — just use RapidAPI's standard auth
- Same endpoints, same quality

---

## 🔧 Self-Hosted Deployment

```bash
git clone https://github.com/dycygds/imgpro
cd imgpro
pip3 install -r requirements.txt
python3 main.py
```

**Environment variables:**

| Variable | Required | Description |
|----------|----------|-------------|
| `STRIPE_SECRET_KEY` | For billing | Stripe secret key (sk_test_... or sk_live_...) |
| `STRIPE_WEBHOOK_SECRET` | For billing | Stripe webhook signing secret |
| `DOMAIN` | Yes | Your domain (default: https://imgpro.xyz) |
| `PORT` | No | Server port (default: 8000) |
| `RAPIDAPI_PROXY_SECRET` | For RapidAPI | Shared secret for proxy auth |

**PM2 Deployment:**
```bash
npm install -g pm2
pm2 start ecosystem.config.js
```

---

## ⚙️ Architecture

```
User → Browser/cURL → Cloudflare (SSL) → cloudflared tunnel → FastAPI → SQLite
                                              ↓
                                      Stripe (billing)
                                              ↓
                                      RapidAPI (gateway)
```

- **FastAPI** — Python async web framework
- **Pillow** — Image processing (no external services)
- **SQLite** — Single-file database
- **PM2** — Process management with auto-restart
- **Cloudflare Tunnel** — Free HTTPS and DDoS protection

---

## 📄 License

MIT
