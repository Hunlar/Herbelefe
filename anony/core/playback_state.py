"""Serialization helpers for resumable Telegram group-call playback."""

from dataclasses import asdict, fields


def serialize_item(item):
    """Serialize a Media/Track without persisting an ephemeral local path."""
    payload = asdict(item)
    payload["kind"] = "track" if item.__class__.__name__.lower().endswith("track") else "media"
    payload["file_path"] = None
    return payload


def deserialize_item(payload, media_type, track_type):
    """Rebuild a queue item from a MongoDB playback snapshot."""
    item_type = track_type if payload.get("kind") == "track" else media_type
    allowed = {field.name for field in fields(item_type)}
    values = {key: value for key, value in payload.items() if key in allowed}
    return item_type(**values)
