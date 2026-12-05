"""Reproduce routing failures from the December voice demo conversation."""
import unittest

from app.analysis_execution import candidate
from app.weather_voice import weather_location


class VoiceLogRoutingTests(unittest.TestCase):
    def test_weather_city_does_not_include_time_words(self):
        for question, city in (
            ('What is the weather in Quezon City today?', 'Quezon City'),
            ('What is the weather in Cebu tonight?', 'Cebu'),
            ('What is the weather in Calamba today?', 'Calamba,Laguna,PH'),
        ):
            with self.subTest(question=question):
                self.assertEqual(weather_location(question), city)

    def test_weather_diagnostics_do_not_request_default_city_conditions(self):
        for question in (
            'what is wrong with open weather map?',
            'What is wrong with OpenWeatherMap? Why cannot you get weather?',
            'Why did the weather lookup fail?',
        ):
            with self.subTest(question=question):
                self.assertIsNone(weather_location(question))

    def test_definitions_feedback_and_news_are_not_imported_data_analysis(self):
        for question in (
            'what is trace in matrix?',
            'What is your behavior and how can we fix that?',
            'what is the latest news in AI today?',
        ):
            with self.subTest(question=question):
                self.assertFalse(candidate(question))

    def test_real_inventory_and_compound_source_analysis_still_route(self):
        for question in (
            "Rank the 3 highest value categories and give their values in Mighty Mart's stock.",
            'Who manages Calamba Park, what is its store code and which region is it in?',
            'Calculate the total stock value by category.',
        ):
            with self.subTest(question=question):
                self.assertTrue(candidate(question))


if __name__ == '__main__':
    unittest.main()
