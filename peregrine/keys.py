"""API keys in the desktop keyring (KWallet or GNOME Keyring), settings in a file."""
import json, os

CONFIG = os.path.expanduser("~/.config/peregrine/config.json")


def _secret():
    import gi
    gi.require_version("Secret", "1")
    from gi.repository import Secret
    return Secret, Secret.Schema.new("io.github.peregrine", Secret.SchemaFlags.NONE,
                                     {"vendor": Secret.SchemaAttributeType.STRING})


def get_key(vendor, env):
    if os.environ.get(env):
        return os.environ[env]
    Secret, schema = _secret()
    return Secret.password_lookup_sync(schema, {"vendor": vendor}, None)


def set_key(vendor, key):
    Secret, schema = _secret()
    if not key:
        return Secret.password_clear_sync(schema, {"vendor": vendor}, None)
    Secret.password_store_sync(schema, {"vendor": vendor}, Secret.COLLECTION_DEFAULT, f"Peregrine: {vendor}", key, None)


DEFAULTS = {"model": "claude:sonnet", "voice": True, "subtitles": True, "wake": False, "history": True, "lock": True, "sleep": True, "wait": 1100,
            "voice_name": "bm_george", "voice_speed": 1.25}


def settings():
    try:
        with open(CONFIG) as f:
            return {**DEFAULTS, **json.load(f)}
    except (OSError, ValueError):
        return dict(DEFAULTS)


def save(**changes):
    new = {**settings(), **changes}
    os.makedirs(os.path.dirname(CONFIG), exist_ok=True)
    with open(CONFIG + ".new", "w") as f:
        json.dump(new, f, indent=1)
    os.replace(CONFIG + ".new", CONFIG)
    return new
