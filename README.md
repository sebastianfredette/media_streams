# Media Streams for Home Assistant

See what's playing on your **Plex** and **Jellyfin** servers: who's watching, what, on which device, how far in, and whether the server is transcoding. It comes with a dashboard card that needs no setup.

## Features

- **UI setup**: add a server under *Settings → Devices & services*; no YAML needed.
- **Steady data**:
  - Sessions keep their order.
  - A client that drops out of one poll doesn't count as a stop and restart.
  - A single failed request doesn't send the sensor to `unknown`.
- **Per server**: a stream count sensor (with the session list), a transcode count, and total bandwidth.
- **Automation events**: `media_streams_session_started` and `media_streams_session_ended`.
- **Dashboard card**:
  - Artwork, smooth progress bars, and transcode and quality badges.
  - A small chart of how many streams there were over the last few hours.
  - All your servers in one list.
  - Installed automatically, with a visual editor.
- **Re-authentication**: if a token stops working, Home Assistant asks for a new one instead of failing silently.
- **Jellyfin 10.11+** works, including servers with legacy authorization turned off.

## Installation

### HACS / Marketplace

1. Add `https://github.com/sebastianfredette/media_streams` as a custom repository (category **Integration**).
2. Install **Media Streams** and restart Home Assistant.

### Manual

Copy `custom_components/media_streams/` into your `config/custom_components/` folder and restart.

## Setup

*Settings → Devices & services → Add integration → Media Streams*. Then pick Plex or Jellyfin and enter:

| Field | Plex | Jellyfin |
| --- | --- | --- |
| Server address | `192.168.1.10` (port 32400 is assumed) or a full URL | `192.168.1.10` (port 8096 is assumed) or a full URL |
| Token | Your [X-Plex-Token](https://support.plex.tv/articles/204059436-finding-an-authentication-token-x-plex-token/) | An API key from *Dashboard → API Keys* |

Add each server separately. Each server's **Configure** button sets:

- **Polling interval** (default 15 s)
- **Grace period** (default 45 s): how long a vanished session stays listed before it counts as stopped.

### Upgrading from 0.x (YAML)

Your existing `sensor: - platform: media_streams` entries are **imported automatically** on first start, and entity IDs like `sensor.media_streams_plex` stay the same. Afterwards:

1. Remove the YAML block (a repair notice will remind you) and restart.
2. If you added `/local/community/media-streams-card/media-streams-card.js` as a dashboard resource, **remove that resource** and delete the old file. The integration now serves the card itself.

## Entities

For a server named *Plex NAS*:

| Entity | State | Notes |
| --- | --- | --- |
| `sensor.plex_nas` | Number of streams | Attributes: `playing`, `paused`, `sessions` |
| `sensor.plex_nas_transcoding` | Number of transcoded streams | |
| `sensor.plex_nas_bandwidth` | Total bitrate (Mbit/s) | Plex reports this accurately; for Jellyfin it is an estimate |

Each entry in `sessions` has:

`id`, `user`, `title`, `subtitle`, `media_type` (`movie`/`episode`/`track`/`live`/`video`/`other`), `state` (`playing`/`paused`/`buffering`), `position`, `duration`, `progress` (%), `device`, `client`, `method` (`direct_play`/`direct_stream`/`transcode`), `quality`, `bitrate` (kbit/s), `location` (Plex: `lan`/`wan`), `started`, `image`.

The session list is not written to the recorder database, so it won't bloat your history. The count is recorded.

## Dashboard card

The card is loaded automatically. Add **Media Streams** from the card picker, or:

```yaml
type: custom:media-streams-card
```

With no options it shows every server. Optional settings:

```yaml
type: custom:media-streams-card
title: Now Playing        # "" hides the header
entities:                 # limit to specific servers
  - sensor.plex_nas
show_artwork: true
show_progress: true
hide_when_empty: false    # hide the card when nothing is playing
history_hours: 6          # small chart of stream count over this many hours; 0 hides it
```

The history chart reads the stream count from Home Assistant's recorder and adds all shown servers together. It needs the recorder to keep those sensors, which it does by default.

Clicking a stream opens the server sensor's details. Artwork is proxied through Home Assistant, so your server token never reaches the browser.

## Automation examples

Notify when someone starts watching remotely:

```yaml
triggers:
  - trigger: event
    event_type: media_streams_session_started
conditions:
  - "{{ trigger.event.data.location == 'wan' }}"
actions:
  - action: notify.mobile_app_phone
    data:
      message: "{{ trigger.event.data.user }} started {{ trigger.event.data.title }} on {{ trigger.event.data.device }}"
```

Dim the lights when a movie starts in the living room:

```yaml
triggers:
  - trigger: event
    event_type: media_streams_session_started
    event_data:
      media_type: movie
      device: Living Room
actions:
  - action: light.turn_off
    target:
      area_id: living_room
```

Event data contains every session field listed above, plus `server`, `server_type` and `config_entry_id`. `session_ended` fires after the grace period.

## Troubleshooting

- **Jellyfin shows nothing / "invalid authentication"**: create a fresh API key under *Dashboard → API Keys*. User passwords don't work.
- **Counts still feel jumpy**: raise the grace period in the integration options.
- **Two Jellyfin streams from one browser show as one**: Jellyfin keeps one session per device, and every tab in a browser counts as the same device. Its own dashboard shows the same thing. Streams on different devices or browsers are counted separately.
- **Card not found after updating**: hard-refresh the browser, and make sure the old `/local/community/media-streams-card/...` resource is removed.
- Download diagnostics from the integration page (tokens are redacted) when opening an issue.

## Development

```bash
python3.13 -m venv .venv && . .venv/bin/activate
pip install -r requirements_test.txt
pytest
```
