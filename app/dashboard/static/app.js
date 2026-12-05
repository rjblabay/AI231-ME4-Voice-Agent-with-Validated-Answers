const $ = id => document.getElementById(id);
let lastMessages = '';
let busy = false;
let available = false;
const text = (id, value) => { $(id).textContent = value; };

function renderMessages(messages) {
  const signature = JSON.stringify(messages);
  if (signature === lastMessages) return;
  lastMessages = signature;
  if (!messages.length) return;
  const container = $('conversation');
  const bottom = container.scrollHeight - container.scrollTop - container.clientHeight < 60;
  container.replaceChildren();
  for (const message of messages) {
    const item = document.createElement('div');
    item.className = `message ${message.role === 'user' ? 'user' : 'assistant'}`;
    const who = document.createElement('span'); who.className = 'who'; who.textContent = message.role === 'user' ? 'You' : 'OnIt';
    const body = document.createElement('span'); body.textContent = message.text;
    item.append(who, body); container.append(item);
  }
  if (bottom) container.scrollTop = container.scrollHeight;
}

const roomInputs = Array.from(document.querySelectorAll('[data-room]'));
const roomColors = {'warm white': '#ffc857', red: '#ff5e72', green: '#45e29d', blue: '#20bfff'};
let roomBusy = false;
let roomRevision = 0;

function renderRoom(room) {
  for (const input of roomInputs) {
    if (input.matches(':active') && input.type === 'range') continue;
    const value = room[input.dataset.room];
    if (input.type === 'checkbox') input.checked = value;
    else input.value = value;
    input.disabled = false;
  }
  text('brightness-value', room.brightness + '%');
  text('target-value', room.temperature_c + ' °C');
  $('lamp').style.color = room.lights_on ? roomColors[room.color] : '#69808a';
  $('lamp').style.opacity = room.lights_on ? 0.35 + 0.65 * room.brightness / 100 : 0.4;
}

for (const input of roomInputs) {
  input.addEventListener('input', () => {
    if (input.dataset.room === 'brightness') text('brightness-value', input.value + '%');
    if (input.dataset.room === 'temperature_c') text('target-value', input.value + ' °C');
  });
  input.addEventListener('change', async () => {
    roomBusy = true;
    roomRevision++;
    roomInputs.forEach(control => control.disabled = true);
    const feedback = input.closest('article').querySelector('[role=status]');
    const value = input.type === 'checkbox' ? input.checked : input.type === 'range' ? Number(input.value) : input.value;
    try {
      const response = await fetch('/api/room', {method: 'POST', headers: {'Content-Type': 'application/json', 'X-ME3-Dashboard': '1'}, body: JSON.stringify({[input.dataset.room]: value})});
      if (!response.ok) throw new Error();
      renderRoom(await response.json());
      feedback.textContent = '';
    } catch {
      feedback.textContent = 'Could not save this setting.';
    } finally {
      roomBusy = false;
      roomRevision++;
      refresh();
    }
  });
}

function render(state, revision) {
  if (!roomBusy && roomRevision === revision && state.data.room) renderRoom(state.data.room);
  const isRunning = state.voice !== 'offline';
  text('voice-label', isRunning ? 'Voice agent is running' : 'Voice agent is offline');
  $('voice-dot').classList.toggle('off', !isRunning);
  text('conversation-status', isRunning ? 'LIVE' : 'OFFLINE');
  const weather = state.data.weather;
  text('temperature', weather ? Math.round(weather.temperature_c) : '—');
  text('condition', weather ? weather.condition : state.errors.weather || 'Loading weather');
  text('location', weather ? `${weather.location}, ${weather.country}` : 'Calamba, Laguna');
  text('weather-meta', weather ? `Feels like ${Math.round(weather.feels_like_c)}° · Humidity ${weather.humidity_percent}%` : 'Current conditions unavailable');
  const pi = state.data.pi;
  text('pi-tag', pi ? (pi.status === 'ok' ? 'ONLINE' : 'DEGRADED') : 'UNAVAILABLE');
  text('cpu', pi && pi.temperature_c != null ? `${pi.temperature_c.toFixed(1)} °C` : '—');
  text('memory', pi && pi.memory_available_bytes != null ? `${(pi.memory_available_bytes / 1073741824).toFixed(1)} GB` : '—');
  text('uptime', pi && pi.uptime_seconds != null ? `${Math.floor(pi.uptime_seconds / 3600)}h ${Math.floor(pi.uptime_seconds % 3600 / 60)}m` : '—');
  const spotify = state.data.spotify;
  available = !!spotify;
  text('track', spotify ? (spotify.track || 'Nothing playing') : 'Spotify unavailable');
  text('artist', spotify ? ((spotify.artists || []).join(', ') || (spotify.playing ? 'Playing' : 'Paused or no active track')) : 'Check the Spotify service');
  $('play').dataset.action = spotify && spotify.playing ? 'pause' : 'play';
  $('play').textContent = spotify && spotify.playing ? '❚❚' : '▶';
  $('play').setAttribute('aria-label', spotify && spotify.playing ? 'Pause' : 'Play');
  document.querySelectorAll('[data-action]').forEach(button => button.disabled = busy || !available);
  if (!busy) text('spotify-feedback', spotify ? (spotify.playing ? 'Playing on Spotify Connect' : 'Select a Spotify Connect device to listen.') : 'Spotify service is not available.');
  const list = $('files'); list.replaceChildren();
  const entries = state.data.files?.entries;
  if (!entries || !entries.length) {
    const empty = document.createElement('div'); empty.className = 'file-empty';
    empty.textContent = entries ? 'Your workspace is empty.' : 'Workspace unavailable.'; list.append(empty);
  } else {
    for (const entry of entries.slice(0, 5)) {
      const row = document.createElement('div'); row.className = 'file-row';
      const html = entry.type === 'file' && /\.html?$/i.test(entry.name);
      const name = document.createElement(html ? 'a' : 'span'); name.textContent = entry.name;
      if (html) { name.href = `/preview/${encodeURIComponent(entry.name)}`; name.target = '_blank'; name.rel = 'noopener noreferrer'; }
      const type = document.createElement('span'); type.textContent = html ? 'Open ↗' : entry.type;
      row.append(name, type); list.append(row);
    }
    if (entries.length > 5 || state.data.files.truncated) {
      const more = document.createElement('div'); more.className = 'file-empty'; more.textContent = 'More files in the agent workspace'; list.append(more);
    }
  }
  renderMessages(state.messages);
}

async function refresh() {
  const revision = roomRevision;
  try {
    const response = await fetch('/api/state', {cache: 'no-store'});
    if (!response.ok) throw new Error('Dashboard unavailable');
    render(await response.json(), revision);
    $('connection').innerHTML = '<i></i> Connected';
  } catch (error) {
    $('connection').textContent = 'Disconnected';
    text('voice-label', 'Dashboard disconnected');
  }
}

document.querySelectorAll('[data-action]').forEach(button => button.addEventListener('click', async () => {
  if (busy || !available) return;
  busy = true;
  document.querySelectorAll('[data-action]').forEach(item => item.disabled = true);
  text('spotify-feedback', 'Sending command…');
  try {
    const response = await fetch('/api/spotify', {method: 'POST', headers: {'Content-Type': 'application/json', 'X-ME3-Dashboard': '1'}, body: JSON.stringify({action: button.dataset.action})});
    if (!response.ok) { const result = await response.json(); throw new Error(result.detail || 'Spotify command failed'); }
    busy = false;
    await refresh();
  } catch (error) {
    busy = false;
    text('spotify-feedback', error.message);
    document.querySelectorAll('[data-action]').forEach(item => item.disabled = !available);
  }
}));
refresh();
setInterval(refresh, 3000);
