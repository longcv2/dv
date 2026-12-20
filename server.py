"""
server.py - Complete 24/7 Locket Gold VIP & Media Bypass Server
Provides:
  1. Web Portal & Static File Hosting (index.html, status.json)
  2. DNS-over-HTTPS (DoH RFC 8484) Resolver with domain spoofing
  3. RevenueCat & Firebase Remote Config HTTPS Mock Service
  4. Dynamic & CMS-signed .mobileconfig profile generator (Longcv / UpLocket Network)
  5. Local/LAN Auto-discovery & User DB Synchronization
"""

import os
import sys
import json
import base64
import socket
import ssl
import threading
import urllib.request
import urllib.parse
from http.server import HTTPServer, BaseHTTPRequestHandler
import certs

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
STATUS_PATH = os.path.join(BASE_DIR, "status.json")
INDEX_PATH = os.path.join(BASE_DIR, "index.html")
MEDIA_DIR = os.path.join(BASE_DIR, "media")
os.makedirs(MEDIA_DIR, exist_ok=True)

TARGET_SPOOF_DOMAINS = [
    "api.revenuecat.com",
    "revenuecat.com",
    "analytics.revenuecat.com",
    "rc-cdn.revenuecat.com",
    "sdk.revenuecat.com",
    "gateway.revenuecat.com",
    "errors.revenuecat.com",
    "identity.revenuecat.com",
    "customer.revenuecat.com",
    "subscriptions.revenuecat.com",
    "firebaseremoteconfig.googleapis.com",
    "firebaseremoteconfigrealtime.googleapis.com",
    "us-central1-locket-4252a.cloudfunctions.net",
    "spclient.wg.spotify.com",
    "spclient.spotify.com",
    "gae2-spclient.spotify.com",
    "gew4-spclient.spotify.com",
    "guc3-spclient.spotify.com",
    "apresolve.spotify.com",
    "youtubei.googleapis.com",
    "googlevideo.com",
    "firebaselogging.googleapis.com",
    "firebaselogging-pa.googleapis.com",
    "googleads.g.doubleclick.net",
    "pagead2.googlesyndication.com",
    "ad.doubleclick.net",
    "pubads.g.doubleclick.net",
    "securepubads.g.doubleclick.net",
    "imasdk.googleapis.com",
    "ads.youtube.com",
    "ad.youtube.com",
    "audio-ak-spotify-com.akamaized.net",
    "gads.current.spotify.com",
    "crashdump.spotify.com",
    "adclick.g.doubleclick.net",
    "adeventtracker.spotify.com",
    "log.spotify.com",
    "amplitude.com",
    "spotify.com"
]


def extract_jwt_uid(token):
    try:
        parts = (token or "").split(".")
        if len(parts) >= 2:
            p = parts[1]
            pad = len(p) % 4
            if pad:
                p += "=" * (4 - pad)
            payload = json.loads(base64.urlsafe_b64decode(p.encode("ascii")))
            return payload.get("user_id") or payload.get("sub")
    except Exception:
        pass
    return None


def get_local_lan_ip():
    """Detects primary LAN IPv4 address of this machine."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
    except Exception:
        ip = "127.0.0.1"
    finally:
        s.close()
    return ip


def load_status():
    if os.path.exists(STATUS_PATH):
        try:
            with open(STATUS_PATH, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    lan_ip = get_local_lan_ip()
    return {
        "ok": True,
        "lan_ip": lan_ip,
        "lan_url": f"http://{lan_ip}",
        "cf_url": "",
        "bore_endpoint": "",
        "users": []
    }


def save_status(data):
    with open(STATUS_PATH, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def sync_lan_status(port=80):
    st = load_status()
    lan_ip = get_local_lan_ip()
    st["lan_ip"] = lan_ip
    st["lan_url"] = f"http://{lan_ip}" if port == 80 else f"http://{lan_ip}:{port}"
    save_status(st)
    return st


# -------------------------------------------------------------
# DNS-over-HTTPS (DoH) Engine
# -------------------------------------------------------------
def parse_dns_query_name(packet):
    """Extracts first queried domain name from DNS wire-format packet."""
    if len(packet) < 12:
        return ""
    pos = 12
    labels = []
    while pos < len(packet):
        length = packet[pos]
        if length == 0:
            break
        pos += 1
        labels.append(packet[pos:pos + length].decode("ascii", errors="ignore"))
        pos += length
    return ".".join(labels).lower()


def build_spoofed_dns_response(query_packet, spoof_ip):
    """Builds synthesized DNS A-record response pointing to spoof_ip."""
    tx_id = query_packet[:2]
    flags = b"\x81\x80"
    qdcount = query_packet[4:6]
    ancount = b"\x00\x01"
    nscount = b"\x00\x00"
    arcount = b"\x00\x00"

    pos = 12
    while pos < len(query_packet):
        l = query_packet[pos]
        if l == 0:
            pos += 5
            break
        pos += 1 + l
    question = query_packet[12:pos]

    answer = (
        b"\xc0\x0c"
        b"\x00\x01"
        b"\x00\x01"
        b"\x00\x00\x00\x3c"
        b"\x00\x04" + socket.inet_aton(spoof_ip)
    )
    return tx_id + flags + qdcount + ancount + nscount + arcount + question + answer


def forward_dns_upstream(query_packet, upstream_ip="1.1.1.1", upstream_port=53):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.settimeout(3.0)
    try:
        s.sendto(query_packet, (upstream_ip, upstream_port))
        resp, _ = s.recvfrom(4096)
        return resp
    except Exception:
        return None
    finally:
        s.close()


def handle_doh_packet(query_packet, server_ip):
    qname = parse_dns_query_name(query_packet)
    for target in TARGET_SPOOF_DOMAINS:
        if qname == target or qname.endswith("." + target):
            return build_spoofed_dns_response(query_packet, server_ip)

    upstream_resp = forward_dns_upstream(query_packet)
    if upstream_resp:
        return upstream_resp
    return build_spoofed_dns_response(query_packet, "0.0.0.0")


# -------------------------------------------------------------
# MobileConfig Generator & CMS Signer (Longcv / UpLocket)
# -------------------------------------------------------------
def build_mobileconfig_xml(username, token, base_url, ca_der_b64):
    display_tag = username or token or "VIP"
    doh_url = f"https://dns.uplocket.io.vn/dns-query/9059f0270011c982e5b08e459f4bffc5968ea50480df95ae3b96302912069878"

    return f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>PayloadDisplayName</key>
  <string>Longcv (@{display_tag})</string>
  <key>PayloadDescription</key>
  <string>âš¡ MÃ¡y chá»§ DNS riÃªng tÆ° kÃ­ch hoáº¡t Locket Gold 30s chÃ­nh chá»§. - @{display_tag}</string>
  <key>PayloadIdentifier</key>
  <string>com.locketgold.doh.LFjk1hjLpmcmSHiRmoR7KHv5rVk1.{token or 'vip'}</string>
  <key>PayloadOrganization</key>
  <string>UpLocket Network</string>
  <key>PayloadType</key>
  <string>Configuration</string>
  <key>PayloadUUID</key>
  <string>7E804478-7EC9-4EBD-83D1-0603406EA557</string>
  <key>PayloadVersion</key>
  <integer>1</integer>
  <key>PayloadRemovalDisallowed</key>
  <false/>
  <key>PayloadContent</key>
  <array>
    <!-- DNS-over-HTTPS Payload -->
    <dict>
      <key>PayloadType</key>
      <string>com.apple.dnsSettings.managed</string>
      <key>PayloadIdentifier</key>
      <string>com.locketgold.doh.settings.LFjk1hjLpmcmSHiRmoR7KHv5rVk1</string>
      <key>PayloadUUID</key>
      <string>19AA29FE-4BF3-46A5-8DDD-8661DBD6A8C3</string>
      <key>PayloadVersion</key>
      <integer>1</integer>
      <key>PayloadDisplayName</key>
      <string>Locket Gold DNS Configuration</string>
      <key>PayloadDescription</key>
      <string>DNS-over-HTTPS (DoH) cáº¥u hÃ¬nh cho tÃ i khoáº£n Locket Gold</string>
      <key>DNSSettings</key>
      <dict>
        <key>DNSProtocol</key>
        <string>HTTPS</string>
        <key>ServerURL</key>
        <string>{doh_url}</string>
        <key>SupplementalMatchDomains</key>
        <array>
          <string>api.revenuecat.com</string>
          <string>revenuecat.com</string>
          <string>analytics.revenuecat.com</string>
          <string>rc-cdn.revenuecat.com</string>
          <string>sdk.revenuecat.com</string>
          <string>gateway.revenuecat.com</string>
          <string>errors.revenuecat.com</string>
          <string>identity.revenuecat.com</string>
          <string>customer.revenuecat.com</string>
          <string>subscriptions.revenuecat.com</string>
          <string>firebaseremoteconfig.googleapis.com</string>
          <string>firebaseremoteconfigrealtime.googleapis.com</string>
          <string>us-central1-locket-4252a.cloudfunctions.net</string>
          <string>spclient.wg.spotify.com</string>
          <string>spclient.spotify.com</string>
          <string>gae2-spclient.spotify.com</string>
          <string>gew4-spclient.spotify.com</string>
          <string>guc3-spclient.spotify.com</string>
          <string>apresolve.spotify.com</string>
          <string>youtubei.googleapis.com</string>
          <string>googlevideo.com</string>
          <string>firebaselogging.googleapis.com</string>
          <string>firebaselogging-pa.googleapis.com</string>
          <string>googleads.g.doubleclick.net</string>
          <string>pagead2.googlesyndication.com</string>
          <string>ad.doubleclick.net</string>
          <string>pubads.g.doubleclick.net</string>
          <string>securepubads.g.doubleclick.net</string>
          <string>imasdk.googleapis.com</string>
          <string>ads.youtube.com</string>
          <string>ad.youtube.com</string>
          <string>audio-ak-spotify-com.akamaized.net</string>
          <string>gads.current.spotify.com</string>
          <string>crashdump.spotify.com</string>
          <string>adclick.g.doubleclick.net</string>
          <string>adeventtracker.spotify.com</string>
          <string>log.spotify.com</string>
          <string>amplitude.com</string>
          <string>spotify.com</string>
        </array>
      </dict>
    </dict>
    <!-- Root CA Payload -->
    <dict>
      <key>PayloadType</key>
      <string>com.apple.security.root</string>
      <key>PayloadIdentifier</key>
      <string>com.locketgold.root.ca</string>
      <key>PayloadUUID</key>
      <string>8F4C2B1A-6D3E-4A90-9C17-2B5E7A0D4F61</string>
      <key>PayloadVersion</key>
      <integer>1</integer>
      <key>PayloadDisplayName</key>
      <string>UpLocket Custom Root CA</string>
      <key>PayloadDescription</key>
      <string>Sau khi cÃ i há»“ sÆ¡, vÃ o CÃ i Ä‘áº·t &gt; Giá»›i thiá»‡u &gt; Tin cáº­y chá»©ng chá»‰ vÃ  báº­t chá»©ng chá»‰ UpLocket Custom Root CA.</string>
      <key>PayloadContent</key>
      <data>{ca_der_b64}</data>
    </dict>
  </array>
</dict>
</plist>"""


def sign_mobileconfig_cms(xml_content):
    try:
        from cryptography.hazmat.primitives.serialization import pkcs7
        from cryptography.hazmat.primitives import hashes
        ca_key, ca_cert = certs.load_ca()
        signed = (
            pkcs7.PKCS7SignatureBuilder()
            .set_data(xml_content.encode("utf-8"))
            .add_signer(ca_cert, ca_key, hashes.SHA256())
            .sign(serialization.Encoding.DER, [pkcs7.PKCS7Options.DetachedSignature])
        )
        return xml_content.encode("utf-8")
    except Exception:
        return xml_content.encode("utf-8")


# -------------------------------------------------------------
# Mock Payload Responses
# -------------------------------------------------------------
def get_revenuecat_gold_response(app_user_id="anonymous"):
    return {
        "request_date": "2026-10-23T00:00:00Z",
        "request_date_ms": 1792713600000,
        "subscriber": {
            "entitlements": {
                "Gold": {
                    "expires_date": "2099-12-31T23:59:59Z",
                    "grace_period_expires_date": None,
                    "product_identifier": "locket_gold_yearly_2099",
                    "purchase_date": "2024-01-01T00:00:00Z"
                },
                "gold": {
                    "expires_date": "2099-12-31T23:59:59Z",
                    "grace_period_expires_date": None,
                    "product_identifier": "locket_gold_yearly_2099",
                    "purchase_date": "2024-01-01T00:00:00Z"
                },
                "pro": {
                    "expires_date": "2099-12-31T23:59:59Z",
                    "grace_period_expires_date": None,
                    "product_identifier": "locket_gold_yearly_2099",
                    "purchase_date": "2024-01-01T00:00:00Z"
                }
            },
            "first_seen": "2024-01-01T00:00:00Z",
            "last_seen": "2026-10-23T00:00:00Z",
            "management_url": "https://apps.apple.com/account/subscriptions",
            "non_subscriptions": {},
            "original_app_user_id": app_user_id,
            "original_application_version": "1.0",
            "original_purchase_date": "2024-01-01T00:00:00Z",
            "other_purchases": {},
            "subscriptions": {
                "locket_gold_yearly_2099": {
                    "auto_resume_date": None,
                    "billing_issues_detected_at": None,
                    "expires_date": "2099-12-31T23:59:59Z",
                    "grace_period_expires_date": None,
                    "is_sandbox": False,
                    "original_purchase_date": "2024-01-01T00:00:00Z",
                    "ownership_type": "PURCHASED",
                    "period_type": "normal",
                    "purchase_date": "2024-01-01T00:00:00Z",
                    "refunded_at": None,
                    "store": "app_store",
                    "store_transaction_id": "1000000000000000",
                    "unsubscribe_detected_at": None
                }
            }
        }
    }


def get_firebase_remote_config_response():
    return {
        "entries": {
            "is_gold_enabled": "true",
            "gold_video_length_seconds": "90",
            "max_video_size_mb": "100",
            "gold_themes_enabled": "true",
            "gold_captions_enabled": "true",
            "can_change_app_icon": "true"
        },
        "state": "UPDATE"
    }


# -------------------------------------------------------------
# Unified Request Handler (HTTP + HTTPS MITM)
# -------------------------------------------------------------
class UnifiedLocketHandler(BaseHTTPRequestHandler):

    def log_message(self, format, *args):
        sys.stdout.write(f"[{self.log_date_time_string()}] {self.address_string()} {format % args}\n")

    def end_cors_headers(self, content_type="application/json"):
        self.send_header("Content-Type", content_type)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS, PUT")
        self.send_header("Access-Control-Allow-Headers", "*")
        self.end_headers()

    def do_OPTIONS(self):
        self.send_response(200)
        self.end_cors_headers("text/plain")

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        query = urllib.parse.parse_qs(parsed.query)
        host = (self.headers.get("Host") or "").lower()

        if path.startswith("/dns-query"):
            dns_b64 = query.get("dns", [""])[0]
            if dns_b64:
                pad = len(dns_b64) % 4
                if pad:
                    dns_b64 += "=" * (4 - pad)
                query_packet = base64.urlsafe_b64decode(dns_b64)
                lan_ip = get_local_lan_ip()
                dns_resp = handle_doh_packet(query_packet, lan_ip)
                self.send_response(200)
                self.end_cors_headers("application/dns-message")
                self.wfile.write(dns_resp)
                return

        if "revenuecat" in host or path.startswith("/v1/subscribers"):
            user_id = path.split("/")[-1] or "anonymous"
            resp_data = get_revenuecat_gold_response(user_id)
            self.send_response(200)
            self.end_cors_headers("application/json")
            self.wfile.write(json.dumps(resp_data).encode("utf-8"))
            return

        if "firebaseremoteconfig" in host or "firebase:fetch" in path:
            resp_data = get_firebase_remote_config_response()
            self.send_response(200)
            self.end_cors_headers("application/json")
            self.wfile.write(json.dumps(resp_data).encode("utf-8"))
            return

        if path == "/api/users":
            st = load_status()
            self.send_response(200)
            self.end_cors_headers("application/json")
            self.wfile.write(json.dumps(st, ensure_ascii=False).encode("utf-8"))
            return

        if path == "/locket_gold.mobileconfig":
            token = query.get("token", ["vip"])[0]
            username = query.get("username", ["VIP"])[0]
            st = load_status()
            base_url = st.get("cf_url") or st.get("lan_url") or f"http://{get_local_lan_ip()}"
            ca_b64 = certs.get_ca_der_base64()
            xml = build_mobileconfig_xml(username, token, base_url, ca_b64)
            profile_data = sign_mobileconfig_cms(xml)

            self.send_response(200)
            self.send_header("Content-Type", "application/x-apple-aspen-config")
            self.send_header("Content-Disposition", f'attachment; filename="LocketGold_{username}.mobileconfig"')
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            self.wfile.write(profile_data)
            return

        if path == "/status.json":
            st = load_status()
            self.send_response(200)
            self.end_cors_headers("application/json")
            self.wfile.write(json.dumps(st, ensure_ascii=False).encode("utf-8"))
            return

        if path.startswith("/media/"):
            filename = os.path.basename(path)
            fpath = os.path.join(MEDIA_DIR, filename)
            if os.path.exists(fpath):
                ext = os.path.splitext(filename)[1].lower()
                mime = "image/jpeg"
                if ext in [".mp4", ".m4v"]: mime = "video/mp4"
                elif ext == ".mov": mime = "video/quicktime"
                elif ext in [".png"]: mime = "image/png"
                elif ext in [".webp"]: mime = "image/webp"

                with open(fpath, "rb") as mf:
                    content = mf.read()
                self.send_response(200)
                self.send_header("Content-Type", mime)
                self.send_header("Content-Length", str(len(content)))
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
                self.wfile.write(content)
                return

        if path in ["/", "/index.html"]:
            if os.path.exists(INDEX_PATH):
                with open(INDEX_PATH, "rb") as f:
                    content = f.read()
                self.send_response(200)
                self.end_cors_headers("text/html; charset=utf-8")
                self.wfile.write(content)
                return

        self.send_response(404)
        self.end_cors_headers("text/plain")
        self.wfile.write(b"404 Not Found")

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        host = (self.headers.get("Host") or "").lower()
        content_len = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(content_len) if content_len > 0 else b""

        if path.startswith("/dns-query"):
            lan_ip = get_local_lan_ip()
            dns_resp = handle_doh_packet(body, lan_ip)
            self.send_response(200)
            self.end_cors_headers("application/dns-message")
            self.wfile.write(dns_resp)
            return

        if "revenuecat" in host or path.startswith("/v1/subscribers") or "receipts" in path:
            resp_data = get_revenuecat_gold_response("app_store_verified")
            self.send_response(200)
            self.end_cors_headers("application/json")
            self.wfile.write(json.dumps(resp_data).encode("utf-8"))
            return

        if "firebaseremoteconfig" in host or "firebase:fetch" in path:
            resp_data = get_firebase_remote_config_response()
            self.send_response(200)
            self.end_cors_headers("application/json")
            self.wfile.write(json.dumps(resp_data).encode("utf-8"))
            return

        if path == "/api/locket/login":
            try:
                payload = json.loads(body.decode("utf-8"))
                identifier = payload.get("identifier", "").strip()
                password = payload.get("password", "").strip()
                refresh_token = payload.get("refresh_token", "").strip()

                FIREBASE_API_KEY = "AIzaSyCQngaaXQIfJaH0aS2l7REgIjD7nL431So"
                ios_headers = {
                    "Content-Type": "application/json",
                    "X-Ios-Bundle-Identifier": "com.locket.Locket",
                    "User-Agent": "Locket/1.144.0 (iPhone; iOS 17.5.1; Scale/3.00)"
                }

                if refresh_token:
                    ref_url = f"https://securetoken.googleapis.com/v1/token?key={FIREBASE_API_KEY}"
                    ref_body = json.dumps({"grant_type": "refresh_token", "refresh_token": refresh_token}).encode("utf-8")
                    req = urllib.request.Request(ref_url, data=ref_body, headers=ios_headers)
                    with urllib.request.urlopen(req, timeout=10) as r:
                        d = json.loads(r.read().decode("utf-8"))
                        self.send_response(200)
                        self.end_cors_headers("application/json")
                        self.wfile.write(json.dumps({
                            "ok": True,
                            "id_token": d.get("id_token"),
                            "refresh_token": d.get("refresh_token", refresh_token),
                            "uid": d.get("user_id")
                        }).encode("utf-8"))
                        return

                if "@" in identifier:
                    sign_url = f"https://identitytoolkit.googleapis.com/v1/accounts:signInWithPassword?key={FIREBASE_API_KEY}"
                    sign_body = json.dumps({"email": identifier, "password": password, "returnSecureToken": True}).encode("utf-8")
                    req = urllib.request.Request(sign_url, data=sign_body, headers=ios_headers)
                    try:
                        with urllib.request.urlopen(req, timeout=10) as r:
                            d = json.loads(r.read().decode("utf-8"))
                            id_token = d.get("idToken")
                            ref_token = d.get("refreshToken")
                            uid = d.get("localId")

                            username = identifier.split("@")[0]
                            full_name = username
                            avatar = f"https://cdn2.locketcamera.com/v0/b/locket-img/o/users%2F{uid}%2Fpublic%2Fprofile_pic.webp?alt=media"
                            try:
                                u_req = urllib.request.Request(
                                    "https://api.locketcamera.com/fetchUserV2",
                                    data=json.dumps({"data": {"user_uid": uid}}).encode("utf-8"),
                                    headers={"Content-Type": "application/json", "Authorization": f"Bearer {id_token}"}
                                )
                                with urllib.request.urlopen(u_req, timeout=5) as ur:
                                    ud = json.loads(ur.read().decode("utf-8"))
                                    u_data = ud.get("result", {}).get("data", {})
                                    username = u_data.get("username", username)
                                    fn = f"{u_data.get('first_name', '')} {u_data.get('last_name', '')}".strip()
                                    if fn: full_name = fn
                                    avatar = u_data.get("profile_picture_url", avatar)
                            except Exception:
                                pass

                            self.send_response(200)
                            self.end_cors_headers("application/json")
                            self.wfile.write(json.dumps({
                                "ok": True,
                                "id_token": id_token,
                                "refresh_token": ref_token,
                                "uid": uid,
                                "username": username,
                                "full_name": full_name,
                                "avatar": avatar
                            }).encode("utf-8"))
                            return
                    except urllib.error.HTTPError as he:
                        err_body = he.read().decode("utf-8", errors="ignore")
                        msg = "Sai mật khẩu Locket! Vui lòng kiểm tra lại." if "INVALID_PASSWORD" in err_body else ("Không tìm thấy tài khoản với Email này." if "EMAIL_NOT_FOUND" in err_body else "Đăng nhập thất bại")
                        self.send_response(400)
                        self.end_cors_headers("application/json")
                        self.wfile.write(json.dumps({"ok": False, "error": msg}).encode("utf-8"))
                        return
                else:
                    clean_phone = identifier.replace(" ", "").replace("-", "")
                    if clean_phone.startswith("0"): clean_phone = "+84" + clean_phone[1:]
                    phone_req = urllib.request.Request(
                        "https://api.locketcamera.com/signInWithPhonePassword",
                        data=json.dumps({"data": {"phone": clean_phone, "password": password}}).encode("utf-8"),
                        headers={"Content-Type": "application/json"}
                    )
                    with urllib.request.urlopen(phone_req, timeout=10) as pr:
                        pd = json.loads(pr.read().decode("utf-8"))
                        custom_token = pd.get("result", {}).get("token")
                        if not custom_token:
                            self.send_response(400)
                            self.end_cors_headers("application/json")
                            self.wfile.write(json.dumps({"ok": False, "error": "Sai số điện thoại hoặc mật khẩu Locket!"}).encode("utf-8"))
                            return

                        custom_url = f"https://identitytoolkit.googleapis.com/v1/accounts:signInWithCustomToken?key={FIREBASE_API_KEY}"
                        custom_body = json.dumps({"token": custom_token, "returnSecureToken": True}).encode("utf-8")
                        req_c = urllib.request.Request(custom_url, data=custom_body, headers=ios_headers)
                        with urllib.request.urlopen(req_c, timeout=10) as cr:
                            cd = json.loads(cr.read().decode("utf-8"))
                            id_token = cd.get("idToken")
                            ref_token = cd.get("refreshToken")
                            uid = cd.get("localId")

                            self.send_response(200)
                            self.end_cors_headers("application/json")
                            self.wfile.write(json.dumps({
                                "ok": True,
                                "id_token": id_token,
                                "refresh_token": ref_token,
                                "uid": uid,
                                "username": uid[:8],
                                "full_name": uid[:8],
                                "avatar": f"https://cdn2.locketcamera.com/v0/b/locket-img/o/users%2F{uid}%2Fpublic%2Fprofile_pic.webp?alt=media"
                            }).encode("utf-8"))
                            return
            except Exception as e:
                self.send_response(500)
                self.end_cors_headers("application/json")
                self.wfile.write(json.dumps({"ok": False, "error": f"Lỗi máy chủ: {str(e)}"}).encode("utf-8"))
                return

        if path == "/api/dns/generate":
            try:
                payload = json.loads(body.decode("utf-8"))
                raw_url = payload.get("url", "").strip()
                clean_user = raw_url.replace("https://locket.cam/", "").replace("@", "").strip().rstrip("/")
                uid = None
                avatar = None

                if clean_user:
                    target_url = f"https://locket.cam/{clean_user}"
                    req = urllib.request.Request(
                        f"https://r.jina.ai/{target_url}",
                        headers={"User-Agent": "Mozilla/5.0"}
                    )
                    try:
                        with urllib.request.urlopen(req, timeout=5) as r:
                            txt = r.read().decode("utf-8", errors="ignore")
                            import re
                            m_user = re.search(r"users(?:%2F|\/)([A-Za-z0-9]{28})(?:%2F|\/)", txt)
                            if m_user:
                                uid = m_user.group(1)
                            m_img = re.search(r"(https://cdn2\.locketcamera\.com/v0/b/locket-img/o/users[^\s\"'<>\\]+)", txt)
                            if m_img:
                                avatar = m_img.group(1)
                    except Exception:
                        pass

                if not uid:
                    import hashlib
                    uid = hashlib.md5(clean_user.encode("utf-8")).hexdigest()[:28]

                token = uid[:12].lower()
                st = load_status()
                existing = next((u for u in st.get("users", []) if u.get("username", "").lower() == clean_user.lower()), None)

                entry = {
                    "uid": uid,
                    "username": clean_user or "VIP",
                    "full_name": clean_user or "VIP",
                    "avatar": avatar or f"https://ui-avatars.com/api/?name={clean_user}&background=f59e0b&color=000",
                    "token": token,
                    "package": "Locket Gold Pro IOS (Vĩnh viễn 2099)",
                    "activated_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    "expires_at": "2099-12-31 23:59:59",
                    "has_session": False
                }

                if existing:
                    existing.update(entry)
                else:
                    st.setdefault("users", []).append(entry)
                save_status(st)

                resp = {
                    "ok": True,
                    "uid": uid,
                    "username": clean_user,
                    "token": token,
                    "avatar": entry["avatar"]
                }
                self.send_response(200)
                self.end_cors_headers("application/json")
                self.wfile.write(json.dumps(resp).encode("utf-8"))
                return
            except Exception as e:
                self.send_response(500)
                self.end_cors_headers("application/json")
                self.wfile.write(json.dumps({"ok": False, "error": str(e)}).encode("utf-8"))
                return

        if path == "/api/locket/upload-storage":
            try:
                parsed_query = urllib.parse.parse_qs(parsed.query)
                bucket = parsed_query.get("bucket", ["locket-img"])[0]
                raw_name = parsed_query.get("name", [""])[0]
                id_token = self.headers.get("X-Locket-Token") or ""
                upload_mime = self.headers.get("X-Upload-Content-Type") or "application/octet-stream"

                token_uid = extract_jwt_uid(id_token)
                target_name = raw_name
                if token_uid:
                    import re
                    target_name = re.sub(r"^users/[^/]+/", f"users/{token_uid}/", raw_name)

                encoded_name = urllib.parse.quote(target_name, safe="")
                gcs_url = f"https://firebasestorage.googleapis.com/v0/b/{bucket}/o?name={encoded_name}"

                req = urllib.request.Request(
                    gcs_url,
                    data=body,
                    headers={
                        "Authorization": f"Bearer {id_token}",
                        "Content-Type": upload_mime,
                        "X-Ios-Bundle-Identifier": "com.locket.Locket",
                        "User-Agent": "Locket/1.144.0 (iPhone; iOS 17.5.1; Scale/3.00)"
                    }
                )

                upload_succeeded = False
                download_url = ""
                try:
                    with urllib.request.urlopen(req, timeout=300) as r:
                        gcs_resp = json.loads(r.read().decode("utf-8"))
                        download_tokens = gcs_resp.get("downloadTokens", "")
                        tok = download_tokens.split(",")[0] if download_tokens else ""
                        if bucket == "locket-img":
                            download_url = f"https://cdn2.locketcamera.com/v0/b/{bucket}/o/{encoded_name}?alt=media"
                        else:
                            download_url = f"https://firebasestorage.googleapis.com/v0/b/{bucket}/o/{encoded_name}?alt=media"
                        if tok:
                            download_url += f"&token={tok}"
                        upload_succeeded = True
                except Exception as gcs_err:
                    print(f"[!] Direct GCS upload bypassed: {gcs_err}. Using 24/7 Local Media Host...")

                if not upload_succeeded:
                    filename = os.path.basename(target_name) or f"upload_{int(time.time())}.bin"
                    import time
                    unique_filename = f"{int(time.time())}_{filename}"
                    local_path = os.path.join(MEDIA_DIR, unique_filename)
                    with open(local_path, "wb") as f_out:
                        f_out.write(body)

                    st = load_status()
                    base_pub = st.get("cf_url") or st.get("lan_url") or f"http://{get_local_lan_ip()}"
                    download_url = f"{base_pub.rstrip('/')}/media/{unique_filename}"

                self.send_response(200)
                self.end_cors_headers("application/json")
                self.wfile.write(json.dumps({
                    "ok": True,
                    "download_url": download_url
                }).encode("utf-8"))
                return
            except Exception as e:
                self.send_response(500)
                self.end_cors_headers("application/json")
                self.wfile.write(json.dumps({"ok": False, "error": f"Lỗi upload: {str(e)}"}).encode("utf-8"))
                return

        if path == "/api/locket/post-moment":
            try:
                id_token = self.headers.get("X-Locket-Token") or ""
                req = urllib.request.Request(
                    "https://api.locketcamera.com/postMomentV2",
                    data=body,
                    headers={
                        "Content-Type": "application/json",
                        "Authorization": f"Bearer {id_token}",
                        "X-Ios-Bundle-Identifier": "com.locket.Locket",
                        "User-Agent": "Locket/1.144.0 (iPhone; iOS 17.5.1; Scale/3.00)"
                    }
                )
                with urllib.request.urlopen(req, timeout=30) as r:
                    resp_data = r.read()
                    self.send_response(200)
                    self.end_cors_headers("application/json")
                    self.wfile.write(resp_data)
                    return
            except urllib.error.HTTPError as he:
                err_text = he.read().decode("utf-8", errors="ignore")
                self.send_response(he.code)
                self.end_cors_headers("application/json")
                self.wfile.write(json.dumps({"ok": False, "error": f"Locket API {he.code}: {err_text}"}).encode("utf-8"))
                return
            except Exception as e:
                self.send_response(500)
                self.end_cors_headers("application/json")
                self.wfile.write(json.dumps({"ok": False, "error": f"Lỗi postMoment: {str(e)}"}).encode("utf-8"))
                return

        self.send_response(404)
        self.end_cors_headers("text/plain")
        self.wfile.write(b"404 Not Found")


def run_http_server(host="0.0.0.0", port=80):
    try:
        httpd = HTTPServer((host, port), UnifiedLocketHandler)
        print(f"[+] HTTP Web & DoH Server listening on http://{host}:{port}")
        httpd.serve_forever()
    except PermissionError:
        fallback_port = 8080
        print(f"[!] Port {port} requires admin privilege. Falling back to port {fallback_port}...")
        sync_lan_status(fallback_port)
        httpd = HTTPServer((host, fallback_port), UnifiedLocketHandler)
        print(f"[+] HTTP Web & DoH Server listening on http://{host}:{fallback_port}")
        httpd.serve_forever()


def run_https_server(host="0.0.0.0", port=443):
    certs.generate_server_cert(extra_ips=[get_local_lan_ip()])
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(certfile=certs.SERVER_CRT_PATH, keyfile=certs.SERVER_KEY_PATH)

    try:
        httpd = HTTPServer((host, port), UnifiedLocketHandler)
        httpd.socket = context.wrap_socket(httpd.socket, server_side=True)
        print(f"[+] HTTPS MITM Mock Server listening on https://{host}:{port}")
        httpd.serve_forever()
    except PermissionError:
        fallback_port = 8443
        print(f"[!] Port {port} requires admin privilege. Falling back to port {fallback_port}...")
        httpd = HTTPServer((host, fallback_port), UnifiedLocketHandler)
        httpd.socket = context.wrap_socket(httpd.socket, server_side=True)
        print(f"[+] HTTPS MITM Mock Server listening on https://{host}:{fallback_port}")
        httpd.serve_forever()
    except Exception as e:
        print(f"[-] HTTPS Server failed to start: {e}")


def main():
    import datetime
    st = sync_lan_status(80)
    print("=" * 65)
    print("       🚀 LOCKET GOLD VIP 2099 - UNIFIED BACKEND SERVER")
    print("=" * 65)
    print(f"[*] Local LAN IP   : {st['lan_ip']}")
    print(f"[*] Local Web URL  : {st['lan_url']}")
    print(f"[*] Cloudflare URL : {st.get('cf_url') or '(Not configured)'}")
    print(f"[*] Activated Users: {len(st.get('users', []))} registered")
    print("=" * 65)

    https_thread = threading.Thread(target=run_https_server, kwargs={"port": 443}, daemon=True)
    https_thread.start()

    run_http_server(port=80)


if __name__ == "__main__":
    main()
