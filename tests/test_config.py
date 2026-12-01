import unittest
from app.config import ConfigurationError, Settings


class ConfigurationTests(unittest.TestCase):
    def test_safe_defaults_and_model_overrides(self):
        defaults = Settings.from_env({})
        self.assertTrue(defaults.dry_run)
        self.assertFalse(defaults.auto_move_enabled)
        self.assertEqual(defaults.mail_sync_interval, 30)
        result = Settings.from_env({'LLM_MODEL': 'base', 'SUMMARY_MODEL': 'summary'})
        self.assertEqual((result.classifier_model, result.summary_model, result.assistant_model), ('base', 'summary', 'base'))

    def test_invalid_config_rejected_without_echoing_values(self):
        for name, value in [('DRY_RUN', 'secret'), ('MAIL_SYNC_INTERVAL', 'secret'),
                            ('LLM_BASE_URL', 'http://user:secret@example.com'), ('LLM_PROVIDER', 'secret')]:
            with self.subTest(name=name), self.assertRaises(ConfigurationError) as caught:
                Settings.from_env({name: value})
            self.assertNotIn('secret', str(caught.exception))

    def test_folder_scope_is_explicit(self):
        self.assertEqual(Settings.from_env({}).mail_sync_scope, 'inbox')
        self.assertEqual(Settings.from_env({'MAIL_SYNC_SCOPE':'all'}).mail_sync_scope, 'all')
        with self.assertRaises(ConfigurationError): Settings.from_env({'MAIL_SYNC_SCOPE':'unexpected'})

    def test_secret_values_not_in_repr(self):
        settings = Settings.from_env({'DATABASE_URL': 'secret', 'LLM_BASE_URL': 'http://example.com/secret'})
        self.assertNotIn('secret', repr(settings))
