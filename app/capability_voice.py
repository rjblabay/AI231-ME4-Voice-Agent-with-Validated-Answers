"""Explicit provider controls take precedence over document and model routing.

The model also receives safe proposal/read tools. These direct routes handle
common controls without depending on a model remembering a capability.
"""
import re


async def capability_turn(text,invoke,started_during_playback=False):
    normal=' '.join(re.findall(r"[a-z0-9']+",text.casefold()))
    command=re.sub(r'^(?:can|could|would|will) you (?:please )?','',normal)
    command=re.sub(r'^please ','',command)
    if normal in {'what can you do','what tools do you have','what are your capabilities'}:
        return ('I can search imported documents and the web, calculate and save results, '
                'publish datasets and repositories, get current weather, control Spotify playback, '
                'and send messages to your configured Telegram chat. Provider connections can be checked on request.')
    if 'telegram' in normal and re.search(r'\b(?:connection|connected|status|health|settings)\b',normal):
        try:
            data=await invoke('telegram','telegram_health',{})
            if data.get('status')!='ok':raise ValueError('Telegram health did not succeed')
            return 'Telegram is connected as '+str(data.get('bot_username') or 'the configured bot')+'.'
        except Exception:
            return 'The Telegram tool is installed, but its connection check failed. Check the bot credentials and service log.'
    if not re.search(r'\b(?:spotify|music|playback|player|track|song|volume|shuffle)\b',normal):return None
    if re.search(r"\b(?:don't|dont|never|do not|how|why|explain|example|if)\b",normal):return None
    if re.search(r'\b(?:status|settings|now playing)\b|\bwhat (?:is|s) playing\b',normal):
        try:
            data=await invoke('spotify','spotify_now_playing',{})
            track=data.get('track')
            return (('Spotify is playing ' if data.get('playing') else 'Spotify is paused on ')+str(track)+
                    (' by '+', '.join(data.get('artists') or []) if data.get('artists') else '')+'.') if track else 'Spotify is connected. No current track is reported.'
        except Exception:
            return 'The Spotify tool is installed, but its connection check failed. Check authorization and the service log.'
    action=None;arguments={};tool='spotify_control'
    if re.match(r'^(?:play|resume|start)\b',command):
        timed=re.fullmatch(r'(?:play|resume|start)(?: (?:the )?(?:music|spotify|playback))?(?: (?:in|on|through) spotify)? for (\d+) seconds?',command)
        if timed and 1<=int(timed[1])<=60:
            tool='spotify_start_timed';arguments={'duration_seconds':int(timed[1])}
        elif re.fullmatch(r'(?:play|resume|start)(?: (?:the )?(?:music|spotify|playback))?(?: (?:in|on|through) spotify)?',command):action='play'
        else:return None
    elif re.fullmatch(r'(?:pause|stop) (?:the )?(?:music|spotify|playback|player|song|track)',command):action='pause'
    elif re.match(r'^(?:skip|next)\b',command):action='next'
    elif re.match(r'^(?:previous|go back)\b',command):action='previous'
    elif re.search(r'\bvolume\b',command):
        value=re.search(r'\b(\d{1,3})(?: percent)?$',command)
        if not value:return None
        if int(value[1])>100:return 'Spotify volume must be between zero and 100 percent.'
        action='volume';arguments={'volume_percent':int(value[1])}
    if action:arguments['action']=action
    if not action and not arguments:return None
    if started_during_playback:return 'Please repeat the Spotify command after I finish speaking.'
    try:
        result=await invoke('spotify',tool,arguments)
        allowed={'playing','accepted'} if tool=='spotify_start_timed' else {'accepted'}
        if result.get('status') not in allowed:raise ValueError('Spotify did not accept the control')
        return 'Spotify accepted the '+(action or 'timed playback')+' command.'
    except Exception:
        return 'Spotify did not confirm the command. Check authorization and that a Spotify Connect device is available.'
