import unittest
from app.memory.profile import preferred_name, asks_for_name


class ProfileTests(unittest.TestCase):
    def test_confirmed_name_is_available_after_restart(self):
        self.assertEqual(preferred_name(), "Demo User")

    def test_natural_spoken_name_question(self):
        self.assertTrue(asks_for_name("Hey, what's my name?"))
        self.assertTrue(asks_for_name("Can you tell me what my name is?"))
        self.assertFalse(asks_for_name("What's the repository name?"))
