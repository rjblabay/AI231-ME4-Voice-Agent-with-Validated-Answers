"""Current weather answers are rendered from API results, without model rewriting."""
import re
from datetime import datetime,timezone


def weather_location(text):
    from app.request_context import is_conversation_feedback
    if is_conversation_feedback(text):return None
    text=re.sub(r'^(?:can|could|would|will) you (?:please )?(?:check|tell me|give me|show me)\s+(?:the\s+)?','',text.strip(),flags=re.I)
    if not re.match(r"^(?:what|how|tell me|weather|is it)\b",text.strip(),re.I):return None
    if not re.search(r'\b(?:weather|temperature outside)\b',text,re.I):return None
    match=re.search(r'\b(?:in|for|at)\s+(.+?)[?.!]*$',text,re.I)
    location=match[1].strip(' .?!') if match else 'Calamba,Laguna,PH'
    location=re.sub(r'\s+(?:today|tonight|right now|currently|this (?:morning|afternoon|evening))$','',location,flags=re.I).strip()
    if re.fullmatch(r'Calamba(?:[ ,]+Laguna)?(?:[ ,]+(?:Philippines|PH))?',location,re.I):
        location='Calamba,Laguna,PH'
    return location


def weather_answer(location):
    from app.mcp.task_tools import current_weather
    data=current_weather(location)
    stamp=datetime.fromtimestamp(data['observed_unix_utc'],timezone.utc).strftime('%H:%M UTC')
    return (f"Current weather in {data['location']}, {data['country']}: {data['condition']}, "
            f"{data['temperature_c']:g} degrees Celsius, feeling like {data['feels_like_c']:g}. "
            f"Source: OpenWeatherMap, observation at {stamp}.")
