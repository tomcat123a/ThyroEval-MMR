import unittest
from unittest.mock import MagicMock, patch

from thyrommr.llm_client import OpenAICompatibleClient, completion_url


class CompletionUrlTests(unittest.TestCase):
    def test_appends_chat_completions(self):
        self.assertEqual(
            completion_url("https://example.invalid/v1/"),
            "https://example.invalid/v1/chat/completions",
        )

    def test_preserves_complete_endpoint(self):
        endpoint = "https://example.invalid/v1/chat/completions"
        self.assertEqual(completion_url(endpoint), endpoint)

    def test_rejects_non_http_url(self):
        with self.assertRaises(ValueError):
            completion_url("file:///tmp/api")


class OpenAICompatibleClientTests(unittest.TestCase):
    @patch("thyrommr.llm_client.requests.Session")
    def test_posts_standard_non_streaming_messages(self, session_factory):
        response = MagicMock()
        response.json.return_value = {
            "id": "response-id",
            "choices": [{
                "message": {"content": '{"ok": true}'},
                "finish_reason": "stop",
            }],
            "usage": {"total_tokens": 12},
        }
        session = session_factory.return_value.__enter__.return_value
        session.post.return_value = response
        client = OpenAICompatibleClient(
            "https://example.invalid/v1", "test-key", timeout=15
        )

        result = client.complete(
            "gpt-5.5",
            [{"role": "user", "content": "Return JSON"}],
            stream=True,
        )

        request = session.post.call_args.kwargs
        self.assertEqual(request["json"]["model"], "gpt-5.5")
        self.assertEqual(request["json"]["stream"], False)
        self.assertEqual(
            request["json"]["messages"],
            [{"role": "user", "content": "Return JSON"}],
        )
        self.assertEqual(result["content"], '{"ok": true}')

    def test_requires_api_key(self):
        with self.assertRaises(ValueError):
            OpenAICompatibleClient("https://example.invalid/v1", "")


if __name__ == "__main__":
    unittest.main()
