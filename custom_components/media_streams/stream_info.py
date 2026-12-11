"""Per-session playback details: what is being sent, and why it is transcoded.

Both servers are reduced to the same shape:

    {
        "reasons": ["HEVC video unsupported", ...],
        "video":     {"decision": "transcode", "source": "HEVC 4K HDR10", "output": "H.264 1080p"},
        "audio":     {"decision": "copy",      "source": "EAC3 5.1",      "output": None},
        "subtitle":  {"decision": "burn",      "source": "English (PGS)", "output": None},
        "container": {"source": "MKV", "output": "MPEG-TS"},
        "source_bitrate": 42100,   # kbit/s
        "hardware": "Intel Quick Sync" | "Software" | None,
        "speed": 1.4, "throttled": False,
        "address": "192.168.1.20", "client_version": "8.39",
    }

decision is one of: direct (played as is), copy (passed through into a new
container), transcode, burn (subtitles drawn into the video).
"""

from __future__ import annotations

import ipaddress
import re
from typing import Any

CODECS = {
    "hevc": "HEVC", "h265": "HEVC", "h264": "H.264", "avc": "H.264", "av1": "AV1",
    "vp9": "VP9", "vp8": "VP8", "mpeg2video": "MPEG-2", "mpeg4": "MPEG-4", "vc1": "VC-1",
    "truehd": "TrueHD", "eac3": "EAC3", "ac3": "AC3", "dca": "DTS", "dts": "DTS",
    "aac": "AAC", "flac": "FLAC", "opus": "Opus", "mp3": "MP3", "alac": "ALAC",
    "pcm": "PCM", "vorbis": "Vorbis",
    "pgs": "PGS", "pgssub": "PGS", "hdmv_pgs_subtitle": "PGS", "srt": "SRT", "subrip": "SRT",
    "ass": "ASS", "ssa": "SSA", "vobsub": "VobSub", "dvd_subtitle": "VobSub", "dvdsub": "VobSub",
    "mov_text": "MOV text", "webvtt": "WebVTT", "vtt": "WebVTT",
}
CONTAINERS = {"mpegts": "MPEG-TS", "ts": "MPEG-TS", "matroska": "MKV", "mkv": "MKV", "mp4": "MP4",
              "hls": "HLS", "dash": "DASH", "webm": "WebM", "avi": "AVI", "mov": "MOV"}
HARDWARE = {"qsv": "Intel Quick Sync", "nvenc": "NVIDIA NVENC", "vaapi": "VA-API",
            "videotoolbox": "VideoToolbox", "amf": "AMD AMF", "rkmpp": "Rockchip MPP",
            "v4l2m2m": "V4L2", "mediacodec": "MediaCodec"}

# Jellyfin's TranscodeReason values, in plain words. Anything not listed is
# turned from CamelCase into a sentence.
JELLYFIN_REASONS = {
    "ContainerNotSupported": "Container unsupported",
    "VideoCodecNotSupported": "Video codec unsupported",
    "AudioCodecNotSupported": "Audio codec unsupported",
    "SubtitleCodecNotSupported": "Subtitles burned in",
    "AudioIsExternal": "Audio track is an external file",
    "SecondaryAudioNotSupported": "Player can't switch audio tracks",
    "VideoProfileNotSupported": "Video profile unsupported",
    "VideoLevelNotSupported": "Video level unsupported",
    "VideoResolutionNotSupported": "Resolution too high for player",
    "VideoBitDepthNotSupported": "Video bit depth unsupported",
    "VideoFramerateNotSupported": "Frame rate unsupported",
    "VideoRangeTypeNotSupported": "HDR format unsupported",
    "VideoCodecTagNotSupported": "Video codec tag unsupported",
    "AudioChannelsNotSupported": "Too many audio channels",
    "AudioProfileNotSupported": "Audio profile unsupported",
    "AudioSampleRateNotSupported": "Audio sample rate unsupported",
    "AudioBitDepthNotSupported": "Audio bit depth unsupported",
    "ContainerBitrateExceedsLimit": "Bitrate over player limit",
    "VideoBitrateNotSupported": "Video bitrate over player limit",
    "AudioBitrateNotSupported": "Audio bitrate over player limit",
    "DirectPlayError": "Direct play failed",
    "StreamCountExceedsLimit": "Too many streams for player",
}


def codec(name: str | None) -> str | None:
    """Display name for a codec."""
    if not name:
        return None
    return CODECS.get(name.lower(), name.upper())


def container(name: str | None) -> str | None:
    """Display name for a container."""
    if not name:
        return None
    first = name.split(",")[0].lower()
    return CONTAINERS.get(first, first.upper())


def channels(count: int | str | None, layout: str | None = None) -> str | None:
    """Display name for an audio channel count."""
    if layout and re.match(r"^\d\.\d", layout):
        return layout.split("(")[0]
    try:
        n = int(count)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return layout or None
    return {1: "Mono", 2: "Stereo", 6: "5.1", 7: "6.1", 8: "7.1"}.get(n, f"{n}ch")


def resolution(height: int | str | None, width: int | str | None = None) -> str | None:
    """Display name for a resolution."""
    try:
        h = int(height or 0)
        w = int(width or 0)
    except (TypeError, ValueError):
        return str(height).upper() if height else None
    if not h and not w:
        return None
    if w >= 3800 or h >= 2100:
        return "4K"
    if w >= 1900 or h >= 1000:
        return "1080p"
    if w >= 1200 or h >= 700:
        return "720p"
    return f"{h}p" if h else None


def join(*parts: str | None) -> str | None:
    """Join the parts that are present."""
    text = " ".join(p for p in parts if p)
    return text or None


def location(address: str | None) -> str | None:
    """lan or wan, from an IP address."""
    if not address:
        return None
    try:
        ip = ipaddress.ip_address(address.split("%")[0])
    except ValueError:
        return None
    return "lan" if ip.is_private or ip.is_loopback or ip.is_link_local else "wan"


def _sentence(camel: str) -> str:
    words = re.sub(r"(?<!^)(?=[A-Z])", " ", camel).lower()
    return words[:1].upper() + words[1:]


def _track(decision: str, source: str | None, output: str | None = None) -> dict[str, Any] | None:
    if not source and not output:
        return None
    return {"decision": decision, "source": source, "output": output if decision == "transcode" else None}


# --------------------------------------------------------------------------- Jellyfin

JELLYFIN_RANGES = {"HDR10": "HDR10", "HDR10Plus": "HDR10+", "HLG": "HLG", "DOVI": "Dolby Vision",
                   "DOVIWithHDR10": "Dolby Vision", "DOVIWithHLG": "Dolby Vision",
                   "DOVIWithSDR": "Dolby Vision", "DOVIWithHDR10Plus": "Dolby Vision"}


def jellyfin_details(raw: dict[str, Any], method: str) -> dict[str, Any]:
    """Details for a Jellyfin session."""
    item: dict[str, Any] = raw.get("NowPlayingItem") or {}
    play: dict[str, Any] = raw.get("PlayState") or {}
    tc: dict[str, Any] = raw.get("TranscodingInfo") or {}
    streams: list[dict[str, Any]] = item.get("MediaStreams") or []
    transcoding = method in ("transcode", "direct_stream") and bool(tc)

    def pick(kind: str, index: int | None) -> dict[str, Any] | None:
        of_kind = [s for s in streams if s.get("Type") == kind]
        if index is not None and index >= 0:
            match = next((s for s in of_kind if s.get("Index") == index), None)
            if match:
                return match
        if kind == "Subtitle":
            return None
        return next((s for s in of_kind if s.get("IsDefault")), of_kind[0] if of_kind else None)

    raw_reasons = tc.get("TranscodeReasons") or []
    if isinstance(raw_reasons, str):
        raw_reasons = [r.strip() for r in raw_reasons.split(",") if r.strip()]
    reasons = [JELLYFIN_REASONS.get(r, _sentence(r)) for r in raw_reasons] if transcoding else []

    v = pick("Video", None)
    video = None
    if v:
        source = join(
            codec(v.get("Codec")),
            resolution(v.get("Height"), v.get("Width")),
            JELLYFIN_RANGES.get(v.get("VideoRangeType") or "")
            or ("HDR" if v.get("VideoRange") == "HDR" else None),
        )
        if transcoding and not tc.get("IsVideoDirect"):
            output = join(codec(tc.get("VideoCodec")), resolution(tc.get("Height"), tc.get("Width")))
            video = _track("transcode", source, output)
        else:
            video = _track("copy" if transcoding else "direct", source)

    a = pick("Audio", play.get("AudioStreamIndex"))
    audio = None
    if a:
        source = join(codec(a.get("Codec")), channels(a.get("Channels"), a.get("ChannelLayout")))
        if a.get("Language") and a.get("Language") not in ("und", "unk"):
            source = f"{source} · {a['Language'].upper()}" if source else a["Language"].upper()
        if transcoding and not tc.get("IsAudioDirect"):
            output = join(codec(tc.get("AudioCodec")), channels(tc.get("AudioChannels")))
            audio = _track("transcode", source, output)
        else:
            audio = _track("copy" if transcoding else "direct", source)

    s = pick("Subtitle", play.get("SubtitleStreamIndex"))
    subtitle = None
    if s:
        label = s.get("DisplayTitle") or join(s.get("Language"), f"({codec(s.get('Codec'))})")
        burned = transcoding and "SubtitleCodecNotSupported" in raw_reasons
        subtitle = _track("burn" if burned else "direct", label)

    source_container = container(item.get("Container"))
    output_container = container(tc.get("Container")) if transcoding else None
    source_bitrate = sum(
        x.get("BitRate") or 0 for x in (v, a) if x
    ) or None

    hardware = None
    if transcoding and video and video["decision"] == "transcode":
        hw = (tc.get("HardwareAccelerationType") or "").lower()
        hardware = HARDWARE.get(hw, hw.upper()) if hw and hw != "none" else "Software"

    return {
        "reasons": reasons,
        "video": video,
        "audio": audio,
        "subtitle": subtitle,
        "container": {"source": source_container, "output": output_container}
        if source_container or output_container
        else None,
        "source_bitrate": round(source_bitrate / 1000) if source_bitrate else None,
        "hardware": hardware,
        "speed": None,
        "throttled": None,
        "address": raw.get("RemoteEndPoint"),
        "client_version": raw.get("ApplicationVersion"),
    }


# --------------------------------------------------------------------------- Plex


def _plex_streams(media: dict[str, Any] | None) -> list[dict[str, Any]]:
    if not media:
        return []
    parts = media.get("Part") or []
    part = next((p for p in parts if p.get("selected")), parts[0] if parts else {})
    return part.get("Stream") or []


def _plex_stream(streams: list[dict[str, Any]], stream_type: int) -> dict[str, Any] | None:
    of_type = [s for s in streams if int(s.get("streamType", 0)) == stream_type]
    return next((s for s in of_type if s.get("selected")), of_type[0] if of_type else None)


def _plex_hdr(stream: dict[str, Any] | None) -> str | None:
    if not stream:
        return None
    if stream.get("DOVIPresent") in (True, 1, "1"):
        return "Dolby Vision"
    trc = (stream.get("colorTrc") or "").lower()
    if trc == "smpte2084":
        return "HDR10"
    if trc == "arib-std-b67":
        return "HLG"
    return None


def plex_details(
    raw: dict[str, Any], method: str, source_media: dict[str, Any] | None
) -> dict[str, Any]:
    """Details for a Plex session.

    In /status/sessions the Media element describes what is being *sent*; for a
    transcode the original comes from the library item (source_media). Plex does
    not say why it transcodes, so reasons are inferred from what changed.
    """
    tc: dict[str, Any] = raw.get("TranscodeSession") or {}
    player: dict[str, Any] = raw.get("Player") or {}
    media_list: list[dict[str, Any]] = raw.get("Media") or [{}]
    sent = next((m for m in media_list if m.get("selected")), media_list[0])
    src = source_media or sent
    src_streams = _plex_streams(src)
    sent_streams = _plex_streams(sent)
    transcoding = bool(tc)

    vd = tc.get("videoDecision") if transcoding else None
    ad = tc.get("audioDecision") if transcoding else None
    sd = tc.get("subtitleDecision") if transcoding else None

    sv = _plex_stream(src_streams, 1)
    src_vcodec = tc.get("sourceVideoCodec") or src.get("videoCodec") or (sv or {}).get("codec")
    src_height = src.get("height") or (sv or {}).get("height")
    src_width = src.get("width") or (sv or {}).get("width")
    video = None
    if src_vcodec or src.get("videoResolution"):
        source = join(
            codec(src_vcodec),
            resolution(src_height, src_width) or (str(src.get("videoResolution")).upper() if src.get("videoResolution") else None),
            _plex_hdr(sv),
        )
        if vd == "transcode":
            output = join(codec(tc.get("videoCodec")), resolution(tc.get("height"), tc.get("width")))
            video = _track("transcode", source, output)
        else:
            video = _track("copy" if transcoding else "direct", source)

    sa = _plex_stream(src_streams, 2)
    src_acodec = tc.get("sourceAudioCodec") or src.get("audioCodec") or (sa or {}).get("codec")
    src_ach = src.get("audioChannels") or (sa or {}).get("channels")
    audio = None
    if src_acodec:
        source = join(codec(src_acodec), channels(src_ach))
        lang = (sa or {}).get("languageCode") or (sa or {}).get("language")
        if lang:
            source = f"{source} · {str(lang)[:3].upper()}"
        if ad == "transcode":
            output = join(codec(tc.get("audioCodec")), channels(tc.get("audioChannels")))
            audio = _track("transcode", source, output)
        else:
            audio = _track("copy" if transcoding else "direct", source)

    sub_stream = _plex_stream(sent_streams, 3) or (
        _plex_stream(src_streams, 3) if sd else None
    )
    subtitle = None
    if sub_stream:
        label = sub_stream.get("displayTitle") or join(
            sub_stream.get("language"), f"({codec(sub_stream.get('codec'))})"
        )
        decision = sd or sub_stream.get("decision") or "direct"
        subtitle = _track("burn" if decision == "burn" else decision, label)

    src_container = container(src.get("container"))
    out_container = container(tc.get("container")) if transcoding else None

    # Reasons, inferred.
    reasons: list[str] = []
    if sd == "burn":
        reasons.append(
            f"{codec((sub_stream or {}).get('codec')) or 'Image-based'} subtitles burned in"
        )
    if vd == "transcode":
        out_vcodec = codec(tc.get("videoCodec"))
        if codec(src_vcodec) and out_vcodec and codec(src_vcodec) != out_vcodec:
            reasons.append(f"{codec(src_vcodec)} video unsupported")
        elif sd != "burn":
            src_res, out_res = resolution(src_height, src_width), resolution(tc.get("height"), tc.get("width"))
            if src_res and out_res and src_res != out_res:
                reasons.append(f"Quality lowered to {out_res} (setting or bandwidth)")
            else:
                reasons.append("Bitrate lowered (setting or bandwidth)")
    if ad == "transcode":
        out_acodec = codec(tc.get("audioCodec"))
        src_ch, out_ch = channels(src_ach), channels(tc.get("audioChannels"))
        if codec(src_acodec) and out_acodec and codec(src_acodec) != out_acodec:
            reasons.append(f"{codec(src_acodec)} audio unsupported")
        elif src_ch and out_ch and src_ch != out_ch:
            reasons.append(f"Audio downmixed ({src_ch} → {out_ch})")
        else:
            reasons.append("Audio bitrate lowered")
    if transcoding and not reasons and src_container and out_container and src_container != out_container:
        reasons.append(f"{src_container} container unsupported")

    hardware = None
    if vd == "transcode":
        title = tc.get("transcodeHwEncodingTitle") or tc.get("transcodeHwDecodingTitle")
        if title:
            hardware = title
        elif tc.get("transcodeHwEncoding") or tc.get("transcodeHwDecoding"):
            hw = (tc.get("transcodeHwEncoding") or tc.get("transcodeHwDecoding") or "").lower()
            hardware = HARDWARE.get(hw, hw.upper())
        else:
            hardware = "Software"

    speed = tc.get("speed")
    try:
        speed = round(float(speed), 1) if speed is not None else None
    except (TypeError, ValueError):
        speed = None

    return {
        "reasons": reasons,
        "video": video,
        "audio": audio,
        "subtitle": subtitle,
        "container": {"source": src_container, "output": out_container}
        if src_container or out_container
        else None,
        "source_bitrate": int(src["bitrate"]) if src.get("bitrate") else None,
        "hardware": hardware,
        "speed": speed,
        "throttled": bool(tc.get("throttled")) if transcoding else None,
        "address": player.get("address") or player.get("remotePublicAddress"),
        "client_version": player.get("version"),
    }
