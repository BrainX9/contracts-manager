"""Sign in with ChatGPT für die gemeinsame, nur von Superusern verwaltete Verbindung."""

import base64
import hashlib
import hmac
import json
import re
import secrets
import time
from datetime import datetime, timedelta, timezone as datetime_timezone
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import Request, urlopen

import jwt
from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from django.conf import settings
from django.db import transaction
from django.utils import timezone

from web.models import AIConfiguration, ChatGPTAuthFlow, ChatGPTConnection, SiteSettings


ISSUER = "https://auth.openai.com"
AUTHORIZE_URL = f"{ISSUER}/api/accounts/authorize"
TOKEN_URL = f"{ISSUER}/api/accounts/oauth/token"
JWKS_URL = f"{ISSUER}/.well-known/jwks.json"
RESOURCE = "https://api.openai.com/v1"
SCOPES = "openid profile email offline_access resource.invoke chatgpt.tokens.use.direct"
PLAN_SCOPE = "chatgpt.tokens.use.direct"
REDIRECT_URI = "http://127.0.0.1:1455/auth/callback"
DYNAMIC_CLIENT_ID = "dynamic_agent_client"
CLIENT_ID_RE = re.compile(r"^oaiapp_[A-Za-z0-9_-]+$")
FLOW_TTL = timedelta(minutes=10)
REFRESH_MARGIN = timedelta(minutes=3)
HTTP_TIMEOUT = 15
MAX_RESPONSE_BYTES = 64 * 1024
MAX_MODEL_RESPONSE_BYTES = 4 * 1024 * 1024
TERMINAL_REFRESH_ERRORS = {
    "invalid_grant", "invalid_refresh_token", "token_expired", "refresh_token_expired",
    "refresh_token_invalidated", "refresh_token_reused", "invalid_client",
}
EXCLUDED_MODELS = re.compile(r"(audio|realtime|transcribe|tts|image|search|instruct|embedding|moderation|codex|whisper)", re.I)
_jwks_cache = {"keys": None, "expires": 0}


class ChatGPTAuthError(Exception):
    """Sichere, für Admins geeignete Meldung eines abgelehnten Anmeldeablaufs."""

    def __init__(self, code, message):
        self.code = code
        super().__init__(message)


class ChatGPTReauthenticationRequired(ChatGPTAuthError):
    def __init__(self):
        super().__init__("needs_reauth", "The ChatGPT connection needs an administrator to sign in again.")


def _fernet():
    secret = settings.SECRET_KEY.encode("utf-8")
    material = HKDF(
        algorithm=hashes.SHA256(), length=32, salt=b"priscoma-chatgpt-token-v1",
        info=b"instance-admin-oauth-token-encryption",
    ).derive(secret)
    return Fernet(base64.urlsafe_b64encode(material))


def encrypt_token(token):
    """Verschlüsselt ein OAuth-Token authentifiziert mit dem SECRET_KEY dieser Instanz."""
    if not token:
        return ""
    return "v1:" + _fernet().encrypt(token.encode("utf-8")).decode("ascii")


def decrypt_token(ciphertext):
    """Entschlüsselt nur bekannte Tokenformate; Key-Wechsel verlangt eine Neuanmeldung."""
    if not ciphertext or not ciphertext.startswith("v1:"):
        raise ChatGPTReauthenticationRequired()
    try:
        return _fernet().decrypt(ciphertext[3:].encode("ascii")).decode("utf-8")
    except (InvalidToken, UnicodeDecodeError, ValueError):
        raise ChatGPTReauthenticationRequired() from None


def start_instance_flow(user):
    """Legt PKCE, state und nonce serverseitig an und baut die Autorisierungsadresse."""
    existing = ChatGPTConnection.objects.filter(owner__isnull=True).first()
    verifier = secrets.token_urlsafe(48)
    state = secrets.token_urlsafe(32)
    nonce = secrets.token_urlsafe(32)
    flow = ChatGPTAuthFlow.objects.create(
        user=user, verifier=verifier, state=state, nonce=nonce,
        saved_client_id=existing.client_id if existing else "",
        expires_at=timezone.now() + FLOW_TTL,
    )
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode("ascii")
    params = {
        "client_id": existing.client_id if existing else DYNAMIC_CLIENT_ID,
        "ext_agent_host_id": SiteSettings.load().chatgpt_ext_agent_host_id,
        "response_type": "code", "redirect_uri": REDIRECT_URI, "resource": RESOURCE,
        "scope": SCOPES, "state": state, "nonce": nonce,
        "code_challenge": challenge, "code_challenge_method": "S256",
    }
    if not existing:
        params["agent_name_hint"] = "Priscoma"
    return flow, f"{AUTHORIZE_URL}?{urlencode(params)}"


def parse_callback_url(value):
    """Nimmt ausschließlich die exakte Loopback-Rückrufadresse samt Query an."""
    if not isinstance(value, str) or len(value) > 8192:
        raise ChatGPTAuthError("wrong_url", "Paste the complete address shown after signing in.")
    try:
        url = urlsplit(value.strip())
        port = url.port
    except ValueError:
        raise ChatGPTAuthError("wrong_url", "Paste the complete address shown after signing in.") from None
    if (url.scheme != "http" or url.hostname != "127.0.0.1" or port != 1455 or
            url.path != "/auth/callback" or url.username or url.password or url.fragment):
        raise ChatGPTAuthError("wrong_url", "The address must start with http://127.0.0.1:1455/auth/callback.")
    params = parse_qs(url.query, keep_blank_values=True, strict_parsing=False)
    for key in ("code", "state", "client_id", "error"):
        if len(params.get(key, [])) > 1:
            raise ChatGPTAuthError("wrong_url", "The sign-in callback address is invalid.")
    return {key: values[0] for key, values in params.items() if values}


def _take_flow(flow_id, user, state):
    """Prüft Eigentümer und Ablaufzeit; ein passender Flow wird atomar genau einmal verbraucht."""
    with transaction.atomic():
        flow = ChatGPTAuthFlow.objects.select_for_update().filter(pk=flow_id, user=user).first()
        if not flow:
            raise ChatGPTAuthError("expired", "This sign-in has expired. Start again.")
        if flow.expires_at <= timezone.now():
            flow.delete()
            raise ChatGPTAuthError("expired", "This sign-in has expired. Start again.")
        if not hmac.compare_digest(flow.state, state or ""):
            flow.delete()
            raise ChatGPTAuthError("state_mismatch", "The sign-in could not be verified. Start again.")
        values = {name: getattr(flow, name) for name in ("verifier", "nonce", "saved_client_id")}
        flow.delete()
        return values


def _read_json_response(response, max_bytes):
    data = response.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise ChatGPTAuthError("provider_unavailable", "ChatGPT returned an oversized response.")
    try:
        return json.loads(data)
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise ChatGPTAuthError("provider_unavailable", "ChatGPT returned an unreadable response.") from None


def _post_token(data):
    request = Request(
        TOKEN_URL, data=urlencode(data).encode("ascii"),
        headers={"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"}, method="POST",
    )
    try:
        with urlopen(request, timeout=HTTP_TIMEOUT) as response:
            result = _read_json_response(response, MAX_RESPONSE_BYTES)
            status = response.status
    except HTTPError as error:
        try:
            body = _read_json_response(error, MAX_RESPONSE_BYTES)
        finally:
            error.close()
        raise ChatGPTAuthError(str(body.get("error") or "token_error"),
                               f"ChatGPT refused the sign-in (HTTP {error.code}).") from None
    except (URLError, TimeoutError, OSError):
        raise ChatGPTAuthError("provider_unavailable", "ChatGPT could not be reached. Try again.") from None
    if status < 200 or status >= 300 or not isinstance(result, dict):
        raise ChatGPTAuthError("provider_unavailable", "ChatGPT returned an invalid token response.")
    for key in ("access_token", "refresh_token", "id_token"):
        if not isinstance(result.get(key), str) or not result[key]:
            raise ChatGPTAuthError("provider_unavailable", "ChatGPT sent an incomplete token response.")
    if not isinstance(result.get("scope"), str) or PLAN_SCOPE not in result["scope"].split():
        raise ChatGPTAuthError("not_eligible", "This ChatGPT account did not grant direct plan usage.")
    return result


def _jwks(force=False):
    now = time.time()
    if not force and _jwks_cache["keys"] and _jwks_cache["expires"] > now:
        return _jwks_cache["keys"]
    request = Request(JWKS_URL, headers={"Accept": "application/json"})
    try:
        with urlopen(request, timeout=HTTP_TIMEOUT) as response:
            body = _read_json_response(response, MAX_RESPONSE_BYTES)
    except (HTTPError, URLError, TimeoutError, OSError):
        raise ChatGPTAuthError("provider_unavailable", "ChatGPT sign-in could not be verified. Try again.") from None
    keys = body.get("keys") if isinstance(body, dict) else None
    if not isinstance(keys, list) or not keys:
        raise ChatGPTAuthError("provider_unavailable", "ChatGPT returned an invalid signing-key list.")
    _jwks_cache.update(keys=keys, expires=now + 3600)
    return keys


def verify_id_token(id_token, client_id, expected_nonce=None):
    """Prüft Signatur und OIDC-Claims des ID-Tokens gegen OpenAIs feste Issuer/JWKS."""
    if not isinstance(id_token, str) or len(id_token) > MAX_RESPONSE_BYTES:
        raise ChatGPTAuthError("invalid_id_token", "The ChatGPT identity token is invalid.")
    try:
        header = jwt.get_unverified_header(id_token)
        if header.get("alg") != "RS256" or not header.get("kid"):
            raise jwt.InvalidTokenError("unsupported signature")
        jwk = next((item for item in _jwks() if item.get("kid") == header["kid"] and item.get("use", "sig") == "sig"), None)
        if jwk is None:
            jwk = next((item for item in _jwks(force=True)
                        if item.get("kid") == header["kid"] and item.get("use", "sig") == "sig"), None)
        if jwk is None:
            raise jwt.InvalidTokenError("unknown signing key")
        claims = jwt.decode(
            id_token, jwt.PyJWK.from_dict(jwk, algorithm="RS256").key, algorithms=["RS256"],
            issuer=ISSUER, audience=client_id,
            options={"require": ["exp", "iss", "aud", "sub"]},
        )
    except (jwt.PyJWTError, StopIteration, KeyError, TypeError, ValueError):
        raise ChatGPTAuthError("invalid_id_token", "The ChatGPT identity token is invalid or expired.") from None
    if not isinstance(claims.get("sub"), str) or not claims["sub"]:
        raise ChatGPTAuthError("invalid_id_token", "The ChatGPT account could not be verified.")
    if expected_nonce is not None and (not isinstance(claims.get("nonce"), str) or
                                       not hmac.compare_digest(claims["nonce"], expected_nonce)):
        raise ChatGPTAuthError("invalid_id_token", "The ChatGPT sign-in nonce did not match.")
    return claims


def list_available_models(access_token):
    """Lädt nur öffentlich gelistete, für Chat und Werkzeuge geeignete Modelle."""
    request = Request(
        f"{RESOURCE}/models", headers={"Authorization": f"Bearer {access_token}", "Accept": "application/json"},
    )
    try:
        with urlopen(request, timeout=HTTP_TIMEOUT) as response:
            body = _read_json_response(response, MAX_MODEL_RESPONSE_BYTES)
    except (HTTPError, URLError, TimeoutError, OSError):
        raise ChatGPTAuthError("models_unavailable", "Available ChatGPT models could not be loaded.") from None
    if not isinstance(body, dict):
        raise ChatGPTAuthError("models_unavailable", "ChatGPT returned an invalid model list.")
    rows = body.get("models", body.get("data"))
    if not isinstance(rows, list):
        raise ChatGPTAuthError("models_unavailable", "ChatGPT returned an invalid model list.")
    choices = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        model_id = row.get("slug") or row.get("id")
        if (not isinstance(model_id, str) or not model_id.startswith(("gpt-", "o1", "o3", "o4")) or
                EXCLUDED_MODELS.search(model_id) or row.get("supported_in_api") is False or
                row.get("visibility") not in (None, "list")):
            continue
        choices.append({"id": model_id, "label": row.get("display_name") or row.get("name") or model_id,
                        "supports_tools": True})
    if not choices:
        raise ChatGPTAuthError("models_unavailable", "The ChatGPT account has no suitable chat models.")
    return sorted(choices, key=lambda item: item["id"])


def finish_instance_flow(flow_id, user, callback_url):
    """Tauscht den Einmal-Code aus, prüft Identität/Scope und speichert getrennte, verschlüsselte Tokens."""
    callback = parse_callback_url(callback_url)
    flow = _take_flow(flow_id, user, callback.get("state", ""))
    if callback.get("error"):
        raise ChatGPTAuthError("authorization_denied", "ChatGPT did not complete the sign-in.")
    client_ids = parse_qs(urlsplit(callback_url.strip()).query).get("client_id", [])
    if len(client_ids) > 1:
        raise ChatGPTAuthError("wrong_url", "The sign-in callback address is invalid.")
    issued_client_id = client_ids[0] if client_ids else ""
    client_id = flow["saved_client_id"] or issued_client_id
    if flow["saved_client_id"]:
        if issued_client_id and issued_client_id != flow["saved_client_id"]:
            raise ChatGPTAuthError("wrong_client", "The sign-in belongs to another ChatGPT client.")
    elif not CLIENT_ID_RE.fullmatch(client_id):
        raise ChatGPTAuthError("wrong_client", "ChatGPT did not issue a valid client registration.")
    code = callback.get("code", "")
    if not code or len(code) > 4096 or not client_id:
        raise ChatGPTAuthError("wrong_url", "The sign-in callback address is incomplete.")
    tokens = _post_token({
        "grant_type": "authorization_code", "client_id": client_id, "code": code,
        "code_verifier": flow["verifier"], "redirect_uri": REDIRECT_URI, "resource": RESOURCE,
    })
    claims = verify_id_token(tokens["id_token"], client_id, flow["nonce"])
    existing = ChatGPTConnection.objects.filter(owner__isnull=True).first()
    if existing and existing.account_subject != claims["sub"]:
        raise ChatGPTAuthError("account_mismatch", "This is another ChatGPT account. Sign out before connecting it.")
    model_list = list_available_models(tokens["access_token"])
    if existing and existing.client_id != client_id:
        raise ChatGPTAuthError("client_mismatch", "This sign-in belongs to another ChatGPT registration.")
    expires_in = tokens.get("expires_in", 3600)
    if not isinstance(expires_in, (int, float)) or expires_in <= 0:
        expires_in = 3600
    jwt_expiry = None
    try:
        payload = jwt.decode(tokens["access_token"], options={"verify_signature": False, "verify_exp": False})
        if isinstance(payload.get("exp"), (int, float)):
            jwt_expiry = datetime.fromtimestamp(payload["exp"], tz=datetime_timezone.utc)
    except (jwt.PyJWTError, ValueError, TypeError, OverflowError):
        pass
    expiry = min(timezone.now() + timedelta(seconds=expires_in), jwt_expiry) if jwt_expiry else timezone.now() + timedelta(seconds=expires_in)
    if claims.get("email_verified") is True and isinstance(claims.get("email"), str):
        email = claims["email"][:254]
    else:
        email = ""
    connection, _created = ChatGPTConnection.objects.update_or_create(
        owner=None,
        defaults={
            "client_id": client_id, "account_subject": claims["sub"], "account_email": email,
            "access_token_encrypted": encrypt_token(tokens["access_token"]),
            "refresh_token_encrypted": encrypt_token(tokens["refresh_token"]),
            "expires_at": expiry - REFRESH_MARGIN, "models_available": model_list,
            "reauth_required": False, "last_error": "",
        },
    )
    return connection


def _token_from_error(error):
    try:
        body = json.loads(error.read(MAX_RESPONSE_BYTES))
    except (ValueError, OSError):
        return "provider_unavailable"
    return body.get("error") if isinstance(body, dict) else "provider_unavailable"


def _require_reauthentication(connection):
    connection.access_token_encrypted = ""
    connection.refresh_token_encrypted = ""
    connection.reauth_required = True
    connection.last_error = "needs_reauth"
    connection.save(update_fields=["access_token_encrypted", "refresh_token_encrypted", "reauth_required",
                                   "last_error", "updated_at"])


def _refresh_locked(connection, rejected_token=""):
    """Muss mit Row-Lock aufgerufen werden, damit rotierende Refresh-Tokens nur einmal genutzt werden."""
    if connection.reauth_required or not connection.access_token_encrypted or not connection.refresh_token_encrypted:
        raise ChatGPTReauthenticationRequired()
    try:
        access = decrypt_token(connection.access_token_encrypted)
        refresh = decrypt_token(connection.refresh_token_encrypted)
    except ChatGPTReauthenticationRequired:
        _require_reauthentication(connection)
        raise
    if rejected_token and access != rejected_token and connection.expires_at and connection.expires_at > timezone.now():
        return access
    if not rejected_token and connection.expires_at and connection.expires_at > timezone.now():
        return access
    request = Request(
        TOKEN_URL, data=urlencode({
            "grant_type": "refresh_token", "client_id": connection.client_id,
            "refresh_token": refresh, "resource": RESOURCE,
        }).encode("ascii"),
        headers={"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"}, method="POST",
    )
    try:
        with urlopen(request, timeout=HTTP_TIMEOUT) as response:
            tokens = _read_json_response(response, MAX_RESPONSE_BYTES)
    except HTTPError as error:
        code = _token_from_error(error)
        if code in TERMINAL_REFRESH_ERRORS:
            connection.access_token_encrypted = ""
            connection.refresh_token_encrypted = ""
            connection.reauth_required = True
            connection.last_error = "needs_reauth"
            connection.save(update_fields=["access_token_encrypted", "refresh_token_encrypted", "reauth_required",
                                           "last_error", "updated_at"])
            raise ChatGPTReauthenticationRequired() from None
        raise ChatGPTAuthError("provider_unavailable", "ChatGPT could not refresh the account token.") from None
    except (URLError, TimeoutError, OSError):
        raise ChatGPTAuthError("provider_unavailable", "ChatGPT could not be reached to refresh the token.") from None
    if not isinstance(tokens, dict) or not isinstance(tokens.get("access_token"), str) or not tokens["access_token"]:
        raise ChatGPTAuthError("provider_unavailable", "ChatGPT returned an invalid refresh response.")
    scopes = tokens.get("scope")
    if scopes is not None and (not isinstance(scopes, str) or PLAN_SCOPE not in scopes.split()):
        connection.access_token_encrypted = ""
        connection.refresh_token_encrypted = ""
        connection.reauth_required = True
        connection.last_error = "needs_reauth"
        connection.save(update_fields=["access_token_encrypted", "refresh_token_encrypted", "reauth_required",
                                       "last_error", "updated_at"])
        raise ChatGPTReauthenticationRequired()
    if tokens.get("id_token"):
        claims = verify_id_token(tokens["id_token"], connection.client_id)
        if claims["sub"] != connection.account_subject:
            connection.access_token_encrypted = ""
            connection.refresh_token_encrypted = ""
            connection.reauth_required = True
            connection.last_error = "needs_reauth"
            connection.save(update_fields=["access_token_encrypted", "refresh_token_encrypted", "reauth_required",
                                           "last_error", "updated_at"])
            raise ChatGPTReauthenticationRequired()
    expires = tokens.get("expires_in", 3600)
    if not isinstance(expires, (int, float)) or expires <= 0:
        expires = 3600
    connection.access_token_encrypted = encrypt_token(tokens["access_token"])
    connection.refresh_token_encrypted = encrypt_token(tokens.get("refresh_token") or refresh)
    connection.expires_at = timezone.now() + timedelta(seconds=expires) - REFRESH_MARGIN
    connection.last_error = ""
    connection.save(update_fields=["access_token_encrypted", "refresh_token_encrypted", "expires_at", "last_error",
                                   "updated_at"])
    return tokens["access_token"]


def get_access_token(rejected_token=""):
    """Gibt einen gültigen Access-Token zurück und serialisiert Refreshes über die DB-Zeilensperre."""
    with transaction.atomic():
        connection = ChatGPTConnection.objects.select_for_update().filter(owner__isnull=True).first()
        if not connection:
            raise ChatGPTReauthenticationRequired()
        if not rejected_token and connection.expires_at and connection.expires_at > timezone.now():
            if not connection.has_tokens:
                raise ChatGPTReauthenticationRequired()
            try:
                return decrypt_token(connection.access_token_encrypted)
            except ChatGPTReauthenticationRequired:
                _require_reauthentication(connection)
                raise
        return _refresh_locked(connection, rejected_token)


def sign_out_instance():
    """Löscht die Verbindung mitsamt beiden verschlüsselten Tokens."""
    ChatGPTConnection.objects.filter(owner__isnull=True).delete()
