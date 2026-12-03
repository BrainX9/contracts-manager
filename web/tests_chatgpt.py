"""Prüfungen für die instanzweite SIWC-Verbindung und Responses API."""

import json
import importlib
import tempfile
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from django.apps import apps
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from assistant import chatgpt_auth
from assistant.providers import ChatGPTResponsesProvider
from web.models import ChatGPTConnection, SiteSettings


class ChatGPTAuthTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.admin = User.objects.create_superuser("admin", "admin@example.test", "secret")
        self.user = User.objects.create_user("user", password="secret")

    def test_oauth_flow_has_state_nonce_pkce_and_is_single_use(self):
        flow, url = chatgpt_auth.start_instance_flow(self.admin)
        from urllib.parse import parse_qs, urlsplit
        params = parse_qs(urlsplit(url).query)
        self.assertEqual(params["state"][0], flow.state)
        self.assertEqual(params["nonce"][0], flow.nonce)
        self.assertEqual(params["code_challenge_method"][0], "S256")
        self.assertTrue(params["code_challenge"][0])
        host_id = SiteSettings.load().chatgpt_ext_agent_host_id
        self.assertRegex(host_id, r"^urn:uuid:[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
        self.assertEqual(params["ext_agent_host_id"][0], host_id)
        values = chatgpt_auth._take_flow(flow.pk, self.admin, flow.state)
        self.assertTrue(values["verifier"])
        with self.assertRaises(chatgpt_auth.ChatGPTAuthError):
            chatgpt_auth._take_flow(flow.pk, self.admin, flow.state)
        other_flow, _ = chatgpt_auth.start_instance_flow(self.admin)
        with self.assertRaises(chatgpt_auth.ChatGPTAuthError):
            chatgpt_auth._take_flow(other_flow.pk, self.user, other_flow.state)

    def test_callback_address_is_exact_and_expired_flow_is_rejected(self):
        for bad in ("http://localhost:1455/auth/callback?code=x&state=y",
                    "http://127.0.0.1:1455/other?code=x&state=y",
                    "https://127.0.0.1:1455/auth/callback?code=x&state=y"):
            with self.subTest(url=bad), self.assertRaises(chatgpt_auth.ChatGPTAuthError):
                chatgpt_auth.parse_callback_url(bad)
        flow, _ = chatgpt_auth.start_instance_flow(self.admin)
        flow.expires_at = timezone.now() - timedelta(seconds=1)
        flow.save(update_fields=["expires_at"])
        with self.assertRaises(chatgpt_auth.ChatGPTAuthError):
            chatgpt_auth._take_flow(flow.pk, self.admin, flow.state)

    def test_tokens_are_encrypted_and_tampering_requires_login(self):
        token = "secret-access-token"
        encrypted = chatgpt_auth.encrypt_token(token)
        self.assertNotIn(token, encrypted)
        self.assertEqual(chatgpt_auth.decrypt_token(encrypted), token)
        with self.assertRaises(chatgpt_auth.ChatGPTReauthenticationRequired):
            chatgpt_auth.decrypt_token(encrypted[:-3] + "xyz")

    def test_id_token_signature_issuer_audience_expiry_and_nonce_are_checked(self):
        private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        public_jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(private_key.public_key()))
        public_jwk.update(kid="test-key", use="sig")
        claims = {"iss": chatgpt_auth.ISSUER, "aud": "oaiapp_test", "sub": "account",
                  "exp": int(timezone.now().timestamp()) + 600, "nonce": "expected"}
        signed = jwt.encode(claims, private_key, algorithm="RS256", headers={"kid": "test-key"})
        with patch("assistant.chatgpt_auth._jwks", return_value=[public_jwk]):
            self.assertEqual(chatgpt_auth.verify_id_token(signed, "oaiapp_test", "expected")["sub"], "account")
            with self.assertRaises(chatgpt_auth.ChatGPTAuthError):
                chatgpt_auth.verify_id_token(signed, "oaiapp_test", "wrong")
            with self.assertRaises(chatgpt_auth.ChatGPTAuthError):
                chatgpt_auth.verify_id_token(signed, "another-client", "expected")

    def test_admin_only_management_and_shared_warning(self):
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(reverse("manage_ai")).status_code, 403)
        self.client.force_login(self.admin)
        response = self.client.get(reverse("manage_ai"))
        self.assertContains(response, "count toward its usage limits")

    def test_model_selection_is_instance_wide_and_connection_tokens_are_not_backed_up(self):
        connection = ChatGPTConnection.objects.create(
            client_id="oaiapp_test", account_subject="subject", access_token_encrypted=chatgpt_auth.encrypt_token("a"),
            refresh_token_encrypted=chatgpt_auth.encrypt_token("r"),
        )
        self.assertIsNone(connection.owner)
        self.assertEqual(ChatGPTConnection.SECRET_FIELDS, ("access_token_encrypted", "refresh_token_encrypted"))
        from contracts.backup import BACKUP_MODELS
        self.assertNotIn("web.chatgptconnection", BACKUP_MODELS)
        self.assertNotIn("web.chatgptauthflow", BACKUP_MODELS)
        self.client.force_login(self.admin)
        page = self.client.get(reverse("manage_ai"))
        self.assertNotContains(page, "v1:")
        self.assertNotContains(page, "access-token")

    def test_existing_bare_host_uuid_is_migrated_to_the_required_urn(self):
        site = SiteSettings.load()
        site.chatgpt_ext_agent_host_id = "6ba394bd-4635-4f32-861d-ef3e70758954"
        site.save(update_fields=["chatgpt_ext_agent_host_id"])
        migration = importlib.import_module("web.migrations.0014_chatgpt_ext_agent_host_id_urn")
        migration.add_host_id_urn_prefix(apps, SimpleNamespace(connection=SimpleNamespace(alias="default")))
        site.refresh_from_db()
        self.assertEqual(site.chatgpt_ext_agent_host_id, "urn:uuid:6ba394bd-4635-4f32-861d-ef3e70758954")

    def test_0_16_0_backup_host_id_is_upgraded(self):
        from contracts.backup_upgrades import upgrade

        rows = [{"model": "web.sitesettings", "fields": {
            "chatgpt_ext_agent_host_id": "6ba394bd-4635-4f32-861d-ef3e70758954",
        }}]
        upgraded = upgrade(rows, "0.16.0")
        self.assertEqual(upgraded[0]["fields"]["chatgpt_ext_agent_host_id"],
                         "urn:uuid:6ba394bd-4635-4f32-861d-ef3e70758954")

    def test_refresh_rotates_encrypted_tokens_before_expiry(self):
        connection = ChatGPTConnection.objects.create(
            client_id="oaiapp_refresh", account_subject="subject",
            access_token_encrypted=chatgpt_auth.encrypt_token("old-access"),
            refresh_token_encrypted=chatgpt_auth.encrypt_token("old-refresh"),
            expires_at=timezone.now() - timedelta(seconds=1),
        )
        class Response:
            status = 200
            def read(self, _limit):
                return json.dumps({"access_token": "new-access", "refresh_token": "new-refresh",
                                   "expires_in": 3600, "scope": chatgpt_auth.PLAN_SCOPE}).encode()
            def __enter__(self): return self
            def __exit__(self, *_args): pass
        with patch("assistant.chatgpt_auth.urlopen", return_value=Response()):
            self.assertEqual(chatgpt_auth.get_access_token(), "new-access")
        connection.refresh_from_db()
        self.assertEqual(chatgpt_auth.decrypt_token(connection.refresh_token_encrypted), "new-refresh")


class ChatGPTResponsesTests(TestCase):
    def test_responses_input_namespace_tools_and_tool_results(self):
        inputs = ChatGPTResponsesProvider.convert_messages([
            {"role": "user", "content": "Hi"},
            {"role": "assistant", "tool_calls": [{"id": "call1", "name": "lookup", "arguments": {"q": "x"}}]},
            {"role": "tool", "tool_call_id": "call1", "name": "lookup", "content": "found"},
        ])
        self.assertEqual(inputs[0]["content"][0], {"type": "input_text", "text": "Hi"})
        self.assertEqual(inputs[1]["type"], "function_call")
        self.assertEqual(inputs[2], {"type": "function_call_output", "call_id": "call1", "output": "found"})
        mapped = ChatGPTResponsesProvider.convert_tools([{"name": "lookup", "description": "Find", "parameters": {"type": "object"}}])
        self.assertEqual(mapped[0]["type"], "namespace")
        self.assertEqual(mapped[0]["tools"][0]["strict"], False)

    def test_image_inputs_use_supported_responses_format_and_pdf_is_explained(self):
        with tempfile.NamedTemporaryFile() as image_file:
            image_file.write(b"image-bytes")
            image_file.flush()
            image_items = ChatGPTResponsesProvider.convert_messages([{
                "role": "tool", "tool_call_id": "image-call", "content": "{\"note\":\"attached\"}",
                "file": {"path": image_file.name, "media_type": "image/jpeg"},
            }])
        self.assertEqual(image_items[-1]["content"][1]["type"], "input_image")
        self.assertTrue(image_items[-1]["content"][1]["image_url"].startswith("data:image/jpeg;base64,"))
        pdf_items = ChatGPTResponsesProvider.convert_messages([{
            "role": "tool", "tool_call_id": "pdf-call", "content": "no extracted text",
            "file": {"path": "/not-read.pdf", "media_type": "application/pdf"},
        }])
        self.assertIn("could not be sent directly", pdf_items[-1]["content"][0]["text"])

    @patch("assistant.chatgpt_auth.get_access_token", return_value="secret")
    @patch("openai.OpenAI")
    def test_payload_disables_storage_and_consumes_complete_stream(self, client_factory, _token):
        response = SimpleNamespace(type="response.output_text.delta", delta="Hello")
        tool = SimpleNamespace(type="response.output_item.done", item={
            "type": "function_call", "call_id": "call1", "name": "lookup", "arguments": '{"q":"x"}',
        })
        done = SimpleNamespace(type="response.completed", response=SimpleNamespace(output=[]))
        client_factory.return_value.responses.create.return_value = [response, tool, done]
        provider = ChatGPTResponsesProvider(SimpleNamespace(model="gpt-4o", timeout=30))
        tool_spec = {"name": "lookup", "description": "Find", "parameters": {"type": "object"}}
        reply = provider.complete("Rules", [{"role": "user", "content": "Hi"}], [tool_spec])
        payload = client_factory.return_value.responses.create.call_args.kwargs
        self.assertFalse(payload["store"])
        self.assertTrue(payload["stream"])
        self.assertEqual(payload["instructions"], "Rules")
        self.assertEqual(payload["tools"][0]["type"], "namespace")
        self.assertEqual(reply.tool_calls, [{"id": "call1", "name": "lookup", "arguments": {"q": "x"}}])
        self.assertEqual(reply.text, "Hello")


class ChatGPTCallbackScopeTests(TestCase):
    def test_token_response_requires_plan_scope(self):
        class Response:
            status = 200
            def read(self, _limit):
                return json.dumps({"access_token": "a", "refresh_token": "r", "id_token": "i", "scope": "openid"}).encode()
            def __enter__(self): return self
            def __exit__(self, *_args): pass
        with patch("assistant.chatgpt_auth.urlopen", return_value=Response()):
            with self.assertRaises(chatgpt_auth.ChatGPTAuthError) as raised:
                chatgpt_auth._post_token({"grant_type": "authorization_code"})
        self.assertEqual(raised.exception.code, "not_eligible")

    def test_account_mismatch_is_rejected(self):
        admin = get_user_model().objects.create_superuser("owner", "owner@example.test", "secret")
        ChatGPTConnection.objects.create(client_id="oaiapp_existing", account_subject="account-a")
        flow, _ = chatgpt_auth.start_instance_flow(admin)
        with patch.object(chatgpt_auth, "_post_token", return_value={
            "access_token": "a", "refresh_token": "r", "id_token": "jwt", "scope": chatgpt_auth.PLAN_SCOPE,
        }), patch.object(chatgpt_auth, "verify_id_token", return_value={"sub": "account-b"}):
            callback = f"{chatgpt_auth.REDIRECT_URI}?code=code&state={flow.state}&client_id=oaiapp_existing"
            with self.assertRaises(chatgpt_auth.ChatGPTAuthError) as raised:
                chatgpt_auth.finish_instance_flow(flow.pk, admin, callback)
        self.assertEqual(raised.exception.code, "account_mismatch")
