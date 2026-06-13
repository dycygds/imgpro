"""Example: Compress an image using ImageOptim API"""
import requests

API_KEY = "YOUR_API_KEY"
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
    print(f"✅ Compressed! {resp.headers['x-original-size']} → {resp.headers['x-compressed-size']} bytes")
    print(f"   Savings: {resp.headers['x-savings-pct']}%")
else:
    print(f"❌ Error: {resp.status_code} - {resp.text}")
