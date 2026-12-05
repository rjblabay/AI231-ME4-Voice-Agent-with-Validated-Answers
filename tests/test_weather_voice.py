import unittest
import tempfile
from pathlib import Path
from unittest.mock import patch,AsyncMock
from app.live_voice import conversation
from test_collection_voice_integration import Playback


class WeatherVoiceTests(unittest.IsolatedAsyncioTestCase):
    async def test_weather_uses_api_and_does_not_generate_forecast(self):
        spoken=[]
        async def tool(client,name,args):
            if name=='tts_stream_start':spoken.append(args['text']);return {'stream_id':'s'}
            if name=='tts_stream_next':return {'status':'done'}
            return {}
        weather={'location':'Calamba','country':'PH','condition':'overcast clouds',
                 'temperature_c':30,'feels_like_c':32,'observed_unix_utc':123}
        with tempfile.TemporaryDirectory() as temp,patch('app.live_voice.ROOT',Path(temp)),\
             patch('app.mcp.task_tools.current_weather',return_value=weather) as api,\
             patch('app.live_voice.tool',tool),patch('app.live_voice.dashboard_event'):
            agent=type('Agent',(),{'process_task':AsyncMock(side_effect=AssertionError('No model weather'))})()
            await conversation(agent,None,Playback(),None,None,'v',transcript='What is the weather in Calamba Laguna?',output_state={'playing':False})
            api.assert_called_once()
        answer=' '.join(spoken)
        self.assertIn('30',answer);self.assertIn('Celsius',answer)
        self.assertIn('OpenWeather',answer);self.assertNotIn('chance of',answer)
