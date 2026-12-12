"""Gambit94 desktop entry point. Delegate existing commands to Antra."""
import argparse
import json
import sys
from pathlib import Path
from types import SimpleNamespace


def tidal_library(args):
    from antra.core.external_music_fetcher import ExternalMusicFetcher

    parser = argparse.ArgumentParser()
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--tidal-library", action="store_true")
    options = parser.parse_args(args)
    try:
        settings = json.loads(options.config.read_text(encoding="utf-8"))
        cfg = SimpleNamespace(**{k: v for k, v in settings.items() if k.startswith("tidal_")})
        data = ExternalMusicFetcher(cfg).tidal_library()
        return {"type": "tidal_library", "data": data}
    except Exception:
        return {"type": "error", "message": "Could not load TIDAL. Check your connection or sign in again."}


if __name__ == "__main__":
    if "--tidal-library" in sys.argv[1:]:
        print(json.dumps(tidal_library(sys.argv[1:])), flush=True)
    else:
        from antra.json_cli import main
        main()
