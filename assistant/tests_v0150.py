"""Prüfungen für Version 0.15.0: Profile und Markdown im Assistenten."""

from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.template import Context, Template
from django.test import TestCase

from assistant import agent, config
from assistant.models import Conversation, Message
from assistant.providers import AnthropicProvider, OpenAIProvider, Reply, get_provider
from contracts import backup
from contracts.models import Provider
from assistant import proposals
from web.models import AIConfiguration, SiteSettings


class AIConfigurationTest(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("profile-test", password="secret")
        SiteSettings.objects.create(pk=1, ai_enabled="on", ai_provider="openai", ai_model="legacy-model",
                                    ai_api_key="legacy-key")

    def test_existing_single_configuration_remains_the_default(self):
        conversation = Conversation.objects.create(user=self.user)
        self.assertEqual(config.conversation_config(conversation).model, "legacy-model")
        self.assertEqual(config.conversation_config(conversation).api_key, "legacy-key")

    def test_next_chat_turn_passes_the_selected_provider_profile(self):
        openai = AIConfiguration.objects.create(name="OpenAI", provider="openai", model="gpt-test",
                                                 base_url="https://openai.example/v1", api_key="key-a")
        anthropic = AIConfiguration.objects.create(name="Claude", provider="anthropic", model="claude-test",
                                                   base_url="https://claude.example", api_key="key-b")
        conversation = Conversation.objects.create(user=self.user, ai_configuration=openai)
        Message.objects.create(conversation=conversation, role=Message.Role.USER, content="first")
        seen = []

        class Provider:
            def complete(self, *args, **kwargs):
                return Reply(text="answer")

        def provider_for(ai):
            seen.append(ai)
            return Provider()

        with patch("assistant.agent.get_provider", side_effect=provider_for), \
             patch("assistant.agent.read_pending_attachments"), \
             patch("assistant.agent.conversation_system_prompt", return_value="system"), \
             patch("assistant.agent.tools.tool_definitions", return_value=[]):
            agent._answer(conversation)
            conversation.ai_configuration = anthropic
            conversation.status = Conversation.Status.IDLE
            conversation.save(update_fields=["ai_configuration", "status"])
            Message.objects.create(conversation=conversation, role=Message.Role.USER, content="second")
            agent._answer(conversation)

        self.assertEqual([(item.provider, item.model, item.api_key) for item in seen], [
            ("openai", "gpt-test", "key-a"), ("anthropic", "claude-test", "key-b"),
        ])

    def test_selected_profile_constructs_a_different_provider_adapter(self):
        openai = AIConfiguration.objects.create(name="OpenAI backend", provider="openai", model="gpt-test",
                                                 api_key="key-a")
        claude = AIConfiguration.objects.create(name="Claude backend", provider="anthropic", model="claude-test",
                                                 api_key="key-b")
        self.assertIsInstance(get_provider(config.for_profile(openai)), OpenAIProvider)
        self.assertIsInstance(get_provider(config.for_profile(claude)), AnthropicProvider)

    def test_assistant_markdown_renders_and_saved_note_round_trips(self):
        note = "# Heading\n\n- one\n- two\n\n[link](https://example.com)\n\n```python\nprint(1)\n```"
        profile = AIConfiguration.objects.create(name="Markdown", provider="openai", model="gpt-test")
        profile.refresh_from_db()
        html = Template("{% load web_format %}{{ value|markdown }}").render(Context({"value": note}))
        self.assertIn("<h1>Heading</h1>", html)
        self.assertIn("<ul>", html)
        self.assertIn('href="https://example.com"', html)
        self.assertIn('<pre><code class="language-python">print(1)', html)
        # Ein vorhandener Klartext-Notizwert bleibt beim Laden darstellbar.
        old_note = "Existing note\nsecond line"
        self.assertIn("Existing note", Template("{% load web_format %}{{ value|markdown }}").render(
            Context({"value": old_note})))

    def test_profile_keys_are_redacted_from_backups_and_kept_on_import(self):
        profile = AIConfiguration.objects.create(name="Private key", provider="openai", model="gpt-test",
                                                 api_key="keep-this-key")
        objects, _counts = backup.serialize_objects()
        row = next(item for item in objects if item["model"] == "web.aiconfiguration")
        self.assertEqual(row["fields"]["api_key"], "")
        secrets = backup.installed_secrets()
        self.assertEqual(secrets["ai_configurations"][profile.name], "keep-this-key")
        AIConfiguration.objects.filter(pk=profile.pk).delete()
        backup.load_into_database([row], secrets)
        self.assertEqual(AIConfiguration.objects.get(name=profile.name).api_key, "keep-this-key")

    def test_assistant_proposal_stores_markdown_notes_for_later_display(self):
        admin = get_user_model().objects.create_superuser("notes-admin", "admin@example.test", "secret")
        conversation = Conversation.objects.create(user=admin)
        note = "## Billing\n\n- monthly\n- by bank transfer\n\n[details](https://example.com)\n\n```text\nREF-123\n```"
        proposal = proposals.create(conversation, "create_provider", {"name": "Example", "notes": note})
        proposals.approve(proposal)
        provider = Provider.objects.get(name="Example")
        provider.refresh_from_db()
        self.assertEqual(provider.notes, note)
        html = Template("{% load web_format %}{{ value|markdown }}").render(Context({"value": provider.notes}))
        self.assertIn("<h2>Billing</h2>", html)
        self.assertIn("<ul>", html)
        self.assertIn('href="https://example.com"', html)
        self.assertIn("REF-123", html)
