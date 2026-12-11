# Media Streams for Home Assistant

See what's playing on your Plex and Jellyfin servers, with a dashboard card.

## Install

1. In HACS, add `https://github.com/sebastianfredette/media_streams` as a custom repository (type: Integration), install **Media Streams**, and restart.
2. *Settings → Devices & services → Add integration → Media Streams*. Pick Plex or Jellyfin and enter the server address and token:
   - **Plex:** your [X-Plex-Token](https://support.plex.tv/articles/204059436-finding-an-authentication-token-x-plex-token/)
   - **Jellyfin:** an API key from *Dashboard → API Keys*

Upgrading from the YAML version? Your config is imported automatically. Then delete the YAML, and remove the old `/local/community/media-streams-card/…` dashboard resource if you added one.

## Card

```yaml
type: custom:media-streams-card
```

Shows every server by default. Click a stream for its playback details. Options: `title`, `entities`, `show_artwork`, `show_progress`, `hide_when_empty`, `history_hours` (0 hides the chart).

## Entities

For each server: a stream count (with a `sessions` attribute listing each stream), a transcode count, and bandwidth.

## Automations

Events `media_streams_session_started` and `media_streams_session_ended` carry the stream's details (`user`, `title`, `media_type`, `device`, `location`, …).

```yaml
triggers:
  - trigger: event
    event_type: media_streams_session_started
    event_data:
      location: wan
actions:
  - action: notify.mobile_app_phone
    data:
      message: "{{ trigger.event.data.user }} is watching {{ trigger.event.data.title }}"
```

## Troubleshooting

- **Counts feel jumpy:** raise the grace period under the integration's *Configure*.
- **Two Jellyfin streams from one browser count as one:** Jellyfin keeps one session per browser.
- **Plex shows the owner instead of a Home profile:** check Plex's own Dashboard. If it shows the owner too, that's what Plex reports.
